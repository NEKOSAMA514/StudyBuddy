"""Verify writing strategies in actual video model requests, checkpoints and results."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import json

import httpx
import pytest

from app.analysis.budgets import message_characters
from app.config import Settings
from app.videos.detailed import DetailedVideoGeneration
from app.errors import TaskPaused
from app.videos.model import ModelClient
from app.videos.prompts import CHAPTER_MODE_INSTRUCTIONS, VIDEO_STYLES
from app.videos.schemas import Outline, VideoChapterPlan
from .fakes import model_content, outline_result


STRATEGIES = ("先解释条件和推导，再用示例说明适用边界。", "按操作顺序整理步骤、结果和遇到的例外。")
MODES = ("叙事与展示", "操作过程")
SUMMARIES = ("第一段讨论条件与推导。", "第二段讨论操作与例外。")
SOURCE_TEXT = "原文条件与过程。"
SEGMENT_TEXT = SOURCE_TEXT * 900


@asynccontextmanager
async def video_flow(folder, texts=(SOURCE_TEXT,), strategies=STRATEGIES, repair_quotes=True, concurrency=2):
    calls, snapshots = [], []
    settings = Settings(llm_key="fake-writing-strategy", llm_stream=False, llm_input_text_limit=12000,
                        llm_section_concurrency=concurrency)
    evidence = [{"id": f"s{i}", "kind": "speech", "start_seconds": i * 100,
                 "end_seconds": i * 100 + 10, "text": text} for i, text in enumerate(texts)]
    original = deepcopy(evidence)

    async def respond(request):
        messages = json.loads(request.content)["messages"]
        payload = json.loads(next(m["content"] for m in messages if m["role"] == "user" and m["content"].startswith("{")))
        operation = next((op for key, op in (("evidence", "outline"), ("chapter", "extract"),
                         ("chapters", "chapters"), ("repairs", "issue_quotes")) if key in payload), "overview")
        calls.append((operation, payload, messages))
        if operation == "outline":
            segment = int(bool(payload.get("context")))
            value = {**outline_result(payload["evidence"][0]["id"]),
                     "content_type": "娱乐与趣闻", "video_summary": SUMMARIES[segment],
                     "writing_strategy": f"  {strategies[segment]}\n"}
            value["chapters"][0]["writing_mode"] = MODES[segment]
        elif operation == "extract":
            chapter = payload["chapter"]
            value = {"facts": [{"text": item["text"][:40]} for item in chapter.get("primary", chapter.get("facts", []))], "issues": []}
        elif operation == "chapters":
            value = {"chapters": [{"chapter_id": c["chapter_id"], "summary": "主要过程与条件。", "markdown": "保留原文条件与过程。",
                     "issues": [{"quote": "不存在的引文", "reason": "条件不明确",
                                 "evidence_ids": c["start_anchor_ids"], "critical": True}] if repair_quotes else []}
                     for c in payload["chapters"]]}
        elif operation == "issue_quotes":
            value = {"repairs": [{"chapter_id": r["chapter_id"], "block_index": r["block_index"], "quote": payload["sources"][0]["text"][:5]}
                                  for r in payload["repairs"]]}
        else:
            value = {"title": "原文主线", "tags": ["过程"], "overview_paragraphs": ["归纳主要内容。"]}
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(value)}, "finish_reason": "stop"}]})

    async with ModelClient(settings) as model:
        await model.client.aclose()
        model.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))

        def coordinator():
            return DetailedVideoGeneration("strategy-test", model, settings, folder, evidence, len(texts) * 100,
                                  asyncio.Event(), lambda: None, lambda _: None, {},
                                  publish=lambda result: snapshots.append(deepcopy(result)), video_title="测试视频")
        yield coordinator, model, calls, snapshots
    assert evidence == original


@pytest.mark.parametrize("segments", [1, 2])
def test_video_writing_strategy_follows_its_segment(tmp_path, segments):
    async def run():
        async with video_flow(tmp_path, texts=(SEGMENT_TEXT,) * segments) as (make, _, calls, snapshots):
            result = await make().run()
            operations = [op for op, _, _ in calls]
            assert operations[0] == "outline" and operations.count("outline") == segments
            assert [op for op in operations if op != "outline"] == ["chapters", "issue_quotes"] * segments + ["overview"]
            outlines = [payload for op, payload, _ in calls if op == "outline"]
            assert all("writing_strategy" not in payload for payload in outlines)
            assert "writing_strategy" not in outlines[0].get("context", {})
            if segments == 2:
                assert outlines[1]["context"]["writing_strategy"] == STRATEGIES[0]
            assert [p["writing_strategy"] for op, p, _ in calls if op == "chapters"] == list(STRATEGIES[:segments])
            for op, payload, messages in calls:
                mode = payload["chapters"][0]["writing_mode"] if op == "chapters" else None
                for name, rule in CHAPTER_MODE_INSTRUCTIONS.items():
                    assert messages[0]["content"].count(rule) == int(name == mode)
            assert all(set(p) == {"repairs", "sources"} for op, p, _ in calls if op == "issue_quotes")
            overview = calls[-1][1]
            assert overview["video_summaries"] == list(SUMMARIES[:segments])
            assert overview.keys() <= {"video_summaries", "video_title", "content_type"}
            if segments == 2:
                assert outlines[1]["context"]["content_type"] == "娱乐与趣闻"
            for op, payload, messages in calls:
                if op in {"chapters", "overview"}:
                    assert payload["content_type"] == "娱乐与趣闻"
                    assert VIDEO_STYLES["娱乐与趣闻"] in messages[0]["content"]
                    assert VIDEO_STYLES["课程或教材"] not in messages[0]["content"]
            assert len(snapshots) == segments
            for index, value in enumerate([*snapshots, result], 1):
                assert value["writing_strategy"] == STRATEGIES[0]
                assert value["content_type"] == "娱乐与趣闻"
                saved = [guide["writing_strategy"] for guide in value["segment_guides"]]
                assert saved == (list(STRATEGIES[:index]) if segments == 2 else [])
            assert all(value["complete"] is False for value in snapshots) and result["complete"]
            count = len(calls)
            cached = make()
            assert await cached.run() == result and len(calls) == count
            assert await cached.run() == result and len(calls) == count
    asyncio.run(run())


@pytest.mark.parametrize("concurrency", [1, 2])
def test_partial_video_resume_restores_strategies_without_replanning_finished_segment(tmp_path, concurrency):
    async def run():
        async with video_flow(tmp_path, texts=(SEGMENT_TEXT, SEGMENT_TEXT), concurrency=concurrency) as (make, _, calls, snapshots):
            first = make()
            publish = first.publish
            def stop_after_segment(value):
                publish(value)
                first.stop.set()
            first.publish = stop_after_segment
            with pytest.raises(TaskPaused):
                await first.run()
            assert len(snapshots) == 1
            assert sum(op == "outline" for op, _, _ in calls) == concurrency
            completed = deepcopy(snapshots[0]["chapters"])
            calls.clear()
            result = await make().run()
            expected = ["chapters", "issue_quotes", "overview"]
            if concurrency == 1:
                expected.insert(0, "outline")
            assert [op for op, _, _ in calls] == expected
            if concurrency == 1:
                assert calls[0][1]["context"]["writing_strategy"] == STRATEGIES[0]
            assert calls[-3][1]["content_type"] == result["content_type"] == "娱乐与趣闻"
            assert calls[-3][1]["writing_strategy"] == STRATEGIES[1]
            assert calls[-3][1]["chapters"][0]["writing_mode"] == MODES[1]
            assert CHAPTER_MODE_INSTRUCTIONS[MODES[1]] in calls[-3][2][0]["content"]
            assert result["writing_strategy"] == STRATEGIES[0]
            assert [guide["writing_strategy"] for guide in result["segment_guides"]] == list(STRATEGIES)
            assert result["chapters"][:len(completed)] == completed
    asyncio.run(run())


@pytest.mark.parametrize(("segment", "before_outline"), [(0, True), (1, True), (1, False)])
def test_video_extraction_uses_only_its_own_planned_strategy(tmp_path, segment, before_outline):
    async def run():
        texts = [SEGMENT_TEXT, SEGMENT_TEXT]
        texts[segment] = "原文条件。" * (6000 if before_outline else 1500)
        strategies = STRATEGIES if before_outline else (STRATEGIES[0], STRATEGIES[1] * 240)
        async with video_flow(tmp_path, texts=texts, strategies=strategies, repair_quotes=False) as (make, model, calls, _):
            result = await make().run()
            assert result["complete"]
            outline_index = [i for i, (op, _, _) in enumerate(calls) if op == "outline"][segment]
            extracts = [(i, payload) for i, (op, payload, _) in enumerate(calls) if op == "extract"]
            assert extracts
            for i, payload in extracts:
                assert payload["chapter"]["chapter_id"] == f"C{segment + 1}"
                assert (i < outline_index) == before_outline
                if before_outline:
                    assert "writing_strategy" not in payload
                    assert "writing_mode" not in payload["chapter"]
                else:
                    assert payload["writing_strategy"] == strategies[segment]
                    assert payload["chapter"]["writing_mode"] == MODES[segment]
            bodies = [p["chapters"][0] for op, p, _ in calls if op == "chapters"]
            assert {c["chapter_id"]: c["writing_mode"] for c in bodies} == {"C1": MODES[0], "C2": MODES[1]}
            for op, payload, messages in calls:
                assert message_characters(messages) <= model.settings.llm_input_text_limit
                without_strategy = deepcopy(payload)
                scope = without_strategy.get("context", {}) if op == "outline" else without_strategy
                if strategy := scope.pop("writing_strategy", None):
                    without_message = {**messages[-1], "content": json.dumps(without_strategy, ensure_ascii=False)}
                    assert message_characters(messages) - message_characters([*messages[:-1], without_message]) == len(strategy)
    asyncio.run(run())


@pytest.mark.parametrize("fields", [{}, {"writing_strategy": None}, {"writing_strategy": ""}, {"writing_strategy": " \n\t "}])
def test_video_outline_requires_nonblank_writing_strategy(fields):
    outline = outline_result("E1")
    outline.pop("writing_strategy")
    with pytest.raises(ValueError, match="writing_strategy"):
        Outline.model_validate({**outline, **fields})


def test_video_type_is_required_and_cannot_change_between_segments(tmp_path):
    plan = outline_result("S1")
    del plan["content_type"]
    with pytest.raises(ValueError, match="content_type"):
        Outline.model_validate(plan)
    with pytest.raises(ValueError, match="content_type"):
        Outline.model_validate({**plan, "content_type": "未知类型"})

    async def run():
        async with video_flow(tmp_path) as (make, _, _, _):
            flow = make()
            flow.previous_segment_outline = {"content_type": "娱乐与趣闻"}
            with pytest.raises(ValueError, match="content_type_must_match"):
                flow.validate("outline", {}, {**plan, "content_type": "课程或教材"})
    asyncio.run(run())


def test_chapter_mode_is_required_and_matches_supported_instructions():
    schema = VideoChapterPlan.model_json_schema()
    assert "writing_mode" in schema["required"]
    assert set(schema["properties"]["writing_mode"]["enum"]) == set(CHAPTER_MODE_INSTRUCTIONS)
    plan = outline_result("S1")
    chapter = plan["chapters"][0]
    del chapter["writing_mode"]
    with pytest.raises(ValueError, match="writing_mode"):
        Outline.model_validate(plan)
    for invalid in ("", "未知", "案例归纳、多对象比较", ["知识讲解", "操作过程"]):
        chapter["writing_mode"] = invalid
        with pytest.raises(ValueError, match="writing_mode"):
            Outline.model_validate(plan)


def test_mixed_modes_are_scoped_to_chapters_and_charged_once_per_batch():
    model = ModelClient(Settings())
    modes = ["叙事与展示", "多对象比较", "叙事与展示", "综合复盘", "事件分析"]
    chapters = [{"chapter_id": f"C{i}", "writing_mode": mode, "facts": [{"text": "内容"}]}
                for i, mode in enumerate(modes, 1)]
    payload = {"writing_strategy": STRATEGIES[0], "chapters": chapters}
    messages = model.messages("chapters", payload)
    sent = json.loads(messages[-1]["content"])
    assert [c["writing_mode"] for c in sent["chapters"]] == modes
    for name, rule in CHAPTER_MODE_INSTRUCTIONS.items():
        assert messages[0]["content"].count(rule) == int(name in modes)
    assert model.input_characters("chapters", payload) == message_characters(messages)
