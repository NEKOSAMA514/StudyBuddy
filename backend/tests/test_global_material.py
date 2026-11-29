import asyncio
import json

from app.config import Settings
from app.videos.global_material import build_final_chapters
from app.videos.global_notes import GlobalVideoGeneration
from app.videos.model import ModelClient


def material_flow(tmp_path, model, repeat=1):
    records = [
        ("a", "speech", 0.125, 2.5, "甲说明第一个问题。" * repeat),
        ("b", "frame", 10, 11, "Fe²⁺ + SCN⁻\n0.01mL"),
        ("gap", "speech", 100, 102, "无关间隔材料"),
        ("earlier", "speech", 160, 161, "用于了解前情"),
        ("cross", "frame", 195, 205, "章首仍可见的实验图"),
        ("c", "speech", 200, 205, "乙补充条件和例外。" * repeat),
    ]
    evidence = [{"id": identifier, "kind": kind, "start_seconds": start, "end_seconds": end, "text": text}
                for identifier, kind, start, end, text in records]
    evidence[0]["speaker"] = "甲"
    evidence[5]["speaker"] = "乙"
    flow = GlobalVideoGeneration("body", model, model.settings, tmp_path, evidence, 210,
                                 asyncio.Event(), lambda: None, lambda stage: None, {})
    items = [{"id": f"L{i}", "start_seconds": start, "end_seconds": end, "evidence_ids": identifiers}
             for i, (start, end, identifiers) in enumerate([
                 (0, 10, ["a"]), (10, 20, ["b"]), (20, 200, ["gap", "earlier", "cross"]), (200, 210, ["c"])
             ], 1)]
    plan = [{"chapter_id": "C1", "title": "实验", "core_question": "如何操作？", "topics": ["条件"],
             "local_item_ids": ["L1", "L2", "L4"]},
            {"chapter_id": "C2", "title": "间隔", "core_question": "讲了什么？", "topics": ["前情"],
             "local_item_ids": ["L3"]}]
    return flow, build_final_chapters(plan, items, flow.all_evidence, flow.original)


def test_global_body_sends_only_owned_ranges_and_their_local_context(tmp_path):
    model = ModelClient(Settings())
    _, chapters = material_flow(tmp_path, model)
    assert chapters[0]["time_ranges"] == [
        {"start_seconds": 0, "end_seconds": 20, "timestamp_basis": "speech"},
        {"start_seconds": 200, "end_seconds": 210, "timestamp_basis": "speech"},
    ]
    assert [item["id"] for item in chapters[0]["primary"]] == ["E1", "E2", "E6"]
    assert [item["id"] for item in chapters[1]["primary"]] == ["E3", "E4", "E5"]
    messages = model.messages("chapters", {"chapters": chapters[:1]})
    assert "material_ranges" in messages[0]["content"]
    assert "New_S1" not in messages[0]["content"]
    assert "无关间隔材料" not in messages[-1]["content"]
    first, later = json.loads(messages[-1]["content"])["chapters"][0]["material_ranges"]
    assert first["primary"] == "[E1] [0.125–2.5 | 语音 | 甲] 甲说明第一个问题。\n[E2] [10–11 | 画面] Fe²⁺ + SCN⁻\n0.01mL\n"
    assert first["context"] == ""
    assert later["primary"] == "[E5] [195–205 | 画面] 章首仍可见的实验图\n[E6] [200–205 | 语音 | 乙] 乙补充条件和例外。\n"
    assert later["context"] == "[160–161 | 语音] 用于了解前情\n"


def test_global_body_keeps_range_and_source_through_repeated_extraction(tmp_path):
    model = ModelClient(Settings())
    flow, chapters = material_flow(tmp_path, model, repeat=120)
    sent = []
    issue = {"kind": "source_issue", "quote": "章首仍可见的实验图", "reason": "画面存疑",
             "evidence_ids": ["E5", "E6"], "critical": True}

    async def generate(operation, payload, validate):
        messages = model.messages(operation, payload)
        packed = json.loads(messages[-1]["content"])
        assert model.input_characters(operation, payload) + model.repair_input_reserve <= model.settings.llm_input_text_limit
        if operation == "extract":
            interval, = packed["chapter"]["material_ranges"]
            sent.append((operation, interval))
            if "primary" in interval:
                return validate({"facts": [{"text": "第一轮信息。" * 135}],
                                 "issues": [issue] if interval["range_id"] == "R2" else []})
            return validate({"facts": [{"text": f"{interval['range_id']} 最终信息。"}], "issues": []})
        chapter, = packed["chapters"]
        sent.append((operation, chapter))
        return validate({"chapters": [{"chapter_id": "C1", "summary": "实验过程",
                                        "markdown": "正文。", "issues": chapter["issues"]}]})

    model.generate = generate
    chapter = chapters[0]
    empty = {**chapter, "material_ranges": [{**interval, "primary": []} for interval in chapter["material_ranges"]]}
    overhead = model.input_characters("chapters", {"video_summary": "导览", "chapters": [empty]})
    model.settings.llm_input_text_limit = overhead + model.repair_input_reserve + 1100

    async def run():
        drafts = await flow.writing([chapter], "导览")
        request_count = len(sent)
        assert await flow.writing([chapter], "导览") == drafts
        assert len(sent) == request_count
        return await flow.source_issues([chapter], drafts)

    issues = asyncio.run(run())
    assert {interval["range_id"] for op, interval in sent if op == "extract" and "primary" in interval} == {"R1", "R2"}
    from_facts = [interval for op, interval in sent if op == "extract" and "facts" in interval]
    assert {interval["range_id"] for interval in from_facts} == {"R1", "R2"}
    assert [(interval["range_id"], interval["facts"][0]["evidence_ids"]) for interval in
            sent[-1][1]["material_ranges"]] == [("R1", ["E1", "E2"]), ("R2", ["E5", "E6"])]
    assert [(item["quote"], item["evidence_ids"]) for item in issues] == [("章首仍可见的实验图", ["cross"])]
