import asyncio
import json
import pytest

from app.config import Settings
from app.videos.global_material import build_final_chapters, resolve_chapter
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
    segments = [{"ref": "P01", "start_seconds": 0, "end_seconds": 200, "left": 0, "right": 5},
                {"ref": "P02", "start_seconds": 200, "end_seconds": 210, "left": 5, "right": 6}]
    plan = [{"chapter_id": "C1", "title": "实验", "core_question": "如何操作？", "topics": ["条件"],
             "source_segment_refs": ["P01", "P02"]},
            {"chapter_id": "C2", "title": "间隔", "core_question": "讲了什么？", "topics": ["前情"],
             "source_segment_refs": ["P01"]}]
    return flow, build_final_chapters(plan, segments, flow.all_evidence)


def test_global_body_selects_its_ranges_within_shared_segments(tmp_path):
    model = ModelClient(Settings())
    flow, chapters = material_flow(tmp_path, model)
    spans = [{"segment_ref": "P01", "first": .125, "last": 10}, {"segment_ref": "P02", "first": 200, "last": 200}]
    used = resolve_chapter(chapters[0], spans)
    assert used["time_ranges"] == [{"start_seconds": .125, "end_seconds": 11, "timestamp_basis": "speech"},
                                   {"start_seconds": 200, "end_seconds": 205, "timestamp_basis": "speech"}]
    assert [item["id"] for item in used["primary"]] == ["E1", "E2", "E6"]
    with pytest.raises(ValueError):
        flow.validate("chapters", {"chapters": chapters[:1]}, {"chapters": [{"chapter_id": "C1",
            "markdown": "正文", "summary": "摘要", "source_ranges": [{**spans[0], "last": 9}]}]})
    messages = model.messages("chapters", {"chapters": chapters[:1]})
    assert "material_ranges" in messages[0]["content"]
    assert "New_S1" not in messages[0]["content"]
    first, later = json.loads(messages[-1]["content"])["chapters"][0]["material_ranges"]
    assert "无关间隔材料" in first["primary"]
    assert first["context"] == "" and "用于了解前情" in later["context"]
    assert later["primary"] == "[200–205 | 语音] 乙补充条件和例外。\n"


def test_global_body_keeps_range_and_source_through_repeated_extraction(tmp_path):
    model = ModelClient(Settings())
    flow, chapters = material_flow(tmp_path, model, repeat=120)
    sent = []
    issue = {"kind": "source_issue", "quote": "乙补充条件和例外。", "reason": "画面存疑",
             "source_seconds": 200, "critical": True}

    async def generate(operation, payload, validate):
        messages = model.messages(operation, payload)
        packed = json.loads(messages[-1]["content"])
        assert model.input_characters(operation, payload) + model.repair_input_reserve <= model.settings.llm_input_text_limit
        if operation == "extract":
            interval, = packed["chapter"]["material_ranges"]
            sent.append((operation, interval))
            if "primary" in interval:
                start = payload["chapter"]["material_ranges"][0]["primary"][0]["start_seconds"]
                return validate({"facts": [{"text": "第一轮信息。" * 135, "first": start, "last": start}],
                                 "issues": [issue] if interval["range_id"] == "P02" else []})
            return validate({"facts": [{**interval["facts"][0], "text": "最终信息。"}], "issues": []})
        chapter, = packed["chapters"]
        sent.append((operation, chapter))
        return validate({"chapters": [{"chapter_id": "C1", "summary": "实验过程",
                                        "markdown": "正文。", "source_ranges": [{"segment_ref": r["range_id"], "first": r["facts"][0]["first"], "last": r["facts"][0]["last"]} for r in chapter["material_ranges"]], "issues": chapter["issues"]}]})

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
    assert {interval["range_id"] for op, interval in sent if op == "extract" and "primary" in interval} == {"P01", "P02"}
    from_facts = [interval for op, interval in sent if op == "extract" and "facts" in interval]
    assert {interval["range_id"] for interval in from_facts} == {"P01", "P02"}
    assert all("evidence_ids" not in f for r in sent[-1][1]["material_ranges"] for f in r["facts"])
    assert [(item["quote"], item["evidence_ids"]) for item in issues] == [("乙补充条件和例外。", ["c"])]
