import asyncio
import json
import pytest

from app.config import Settings
from app.videos.global_material import build_final_chapters, extract_fact_sources, resolve_chapter
from app.videos.global_notes import GlobalVideoGeneration
from app.videos.model import ModelClient
from app.videos.schemas import ground_detailed_result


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


@pytest.fixture
def replay_chapter(tmp_path):
    records = [
        ("speech", 297.92, 316, "先解释故事里的问题。"),
        ("speech", 316, 337, "接着说明冲突。"),
        ("frame", 337, 338, "画面署名"),
        ("frame", 338, 339, "节目角标"),
        ("speech", 339.21, 362, "用例子收束这次讨论。"),
        ("speech", 823.52, 827, "另一处独立问答。"),
    ]
    evidence = [{"id": str(n), "kind": kind, "start_seconds": start, "end_seconds": end, "text": text}
                for n, (kind, start, end, text) in enumerate(records)]
    model = ModelClient(Settings())
    flow = GlobalVideoGeneration("replay", model, model.settings, tmp_path, evidence, 830,
                                 asyncio.Event(), lambda: None, lambda stage: None, {})
    segments = [{"ref": "P01", "start_seconds": 0, "end_seconds": 830, "left": 0, "right": len(records)}]
    plan = [{"chapter_id": "C1", "title": "故事冲突", "core_question": "如何组织冲突？",
             "topics": ["例子"], "source_segment_refs": ["P01"]}]
    chapter, = build_final_chapters(plan, segments, flow.all_evidence)
    return flow, chapter


def test_extracted_passage_can_span_omitted_screen_text(replay_chapter):
    flow, chapter = replay_chapter
    interval, = chapter["material_ranges"]
    facts = [{"text": "解释冲突", "first": 297.92, "last": 316},
             {"text": "举例", "first": 339.21, "last": 339.21}]
    extracted = extract_fact_sources(interval, {"facts": facts, "issues": []})
    reduced = {**{key: value for key, value in interval.items() if key != "primary"}, "facts": extracted["facts"]}
    combined = {"text": "解释冲突并举例", "first": 297.92, "last": 339.21}
    request = {**chapter, "material_ranges": [reduced]}
    checked = flow.validate("extract", {"chapter": request}, {"facts": [combined], "issues": []})
    assert extract_fact_sources(reduced, checked)["facts"][0]["evidence_ids"] == ["E1", "E2", "E5"]
    draft = {"chapter_id": "C1", "markdown": "正文", "source_ranges": [
        {"segment_ref": "P01", "first": combined["first"], "last": combined["last"]}]}
    validated = flow.validate("chapters", {"chapters": [request]}, {"chapters": [draft]})
    used = resolve_chapter(chapter, validated["chapters"][0]["source_ranges"])
    assert used["time_ranges"] == [{"start_seconds": 297.92, "end_seconds": 362, "timestamp_basis": "speech"}]
    with pytest.raises(ValueError, match="首末"):
        flow.validate("extract", {"chapter": request}, {"facts": [{**combined, "last": 338}], "issues": []})


def test_nearby_replay_ranges_merge_and_distant_passages_keep_their_own_location(replay_chapter):
    flow, chapter = replay_chapter
    used = resolve_chapter(chapter, [{"segment_ref": "P01", "first": t, "last": u}
                                     for t, u in [(823.52, 823.52), (297.92, 316), (339.21, 339.21)]])
    ids = [e["id"] for e in used["primary"]]
    issue = {"chapter_id": "C1", "quote": "节目角标", "evidence_ids": ["E4"]}
    result = {"range_selection": "chapter", "evidence_ids": ids, "source_issues": [issue], "chapters": [
        {"chapter_id": "C1", "evidence_ids": ids, "time_ranges": used["time_ranges"]}]}
    chapters, issues = ground_detailed_result(result, {e["id"]: e for e in flow.all_evidence}, 830, True)
    assert chapters[0]["time_ranges"] == [{"start_seconds": 297.92, "end_seconds": 362, "timestamp_basis": "speech"},
                                         {"start_seconds": 823.52, "end_seconds": 827, "timestamp_basis": "speech"}]
    assert issues[0]["time_ranges"] == [{"start_seconds": 338, "end_seconds": 339, "timestamp_basis": "frame"}]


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
        first_attempt = not any(op == "chapters" for op, _ in sent)
        sent.append((operation, chapter))
        if first_attempt:
            raise RuntimeError("中断正文生成")
        return validate({"chapters": [{"chapter_id": "C1", "summary": "实验过程",
                                        "markdown": "正文。", "source_ranges": [{"segment_ref": r["range_id"], "first": r["facts"][0]["first"], "last": r["facts"][0]["last"]} for r in chapter["material_ranges"]], "issues": chapter["issues"]}]})

    model.generate = generate
    chapter = chapters[0]
    empty = {**chapter, "material_ranges": [{**interval, "primary": []} for interval in chapter["material_ranges"]]}
    overhead = model.input_characters("chapters", {"video_summary": "导览", "chapters": [empty]})
    model.settings.llm_input_text_limit = overhead + model.repair_input_reserve + 1100

    async def run():
        with pytest.raises(RuntimeError, match="中断正文生成"):
            await flow.writing([chapter], "导览")
        extract_count = sum(op == "extract" for op, _ in sent)
        drafts = await flow.writing([chapter], "导览")
        assert sum(op == "extract" for op, _ in sent) == extract_count
        request_count = len(sent)
        assert await flow.writing([chapter], "导览") == drafts
        assert len(sent) == request_count
        return await flow.source_issues([chapter], drafts)

    issues = asyncio.run(run())
    assert {interval["range_id"] for op, interval in sent if op == "extract" and "primary" in interval} == {"P01", "P02"}
    from_facts = [interval for op, interval in sent if op == "extract" and "facts" in interval]
    assert {interval["range_id"] for interval in from_facts} == {"P01", "P02"}
    assert all("source_ids" not in interval for interval in from_facts + sent[-1][1]["material_ranges"])
    assert all("evidence_ids" not in f for r in sent[-1][1]["material_ranges"] for f in r["facts"])
    assert [(item["quote"], item["evidence_ids"]) for item in issues] == [("乙补充条件和例外。", ["c"])]
