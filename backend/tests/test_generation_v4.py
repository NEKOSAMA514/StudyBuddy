from app.analysis.budgets import message_characters
import asyncio
from copy import deepcopy
import json
import pytest
from app.videos.detailed import DetailedVideoGeneration
from app.errors import TaskPaused
from app.videos.notes import notes_markdown, notes_text
from app.config import Settings
from app.errors import AppError
from .fakes import FakeModel, WRITING_STRATEGY


def sources(count=12, text_size=250, kind="speech"):
    return [{"id": f"source-{i}", "kind": kind, "start_seconds": i,
             "end_seconds": i + .5 if kind == "speech" else i,
             "text": f"主题{i}：" + "".join(f"第{i}-{j}项完整材料。" for j in range(text_size))} for i in range(count)]


def plan(anchors):
    return [{"title": i["id"], "core_question": "核心问题", "topics": ["子主题"], "writing_mode": "知识讲解", "start_anchor_ids": [i["id"]]}
            for i in anchors]


class PlannerModel(FakeModel):
    def __init__(self, settings):
        super().__init__(settings)
        self.inputs = []

    async def generate(self, operation, payload, validate):
        self.inputs.append((operation, deepcopy(payload)))
        if operation == "outline":
            self.calls += 1
            return validate({"content_type": "课程或教材", "writing_strategy": WRITING_STRATEGY, "chapters": plan(payload["anchors"]), "video_summary": "介绍各主题的主要内容。"})
        return await super().generate(operation, payload, validate)


def flow(tmp_path, model_type=PlannerModel, evidence=None, budget=12000, concurrency=3, duration=30, body_budget=None):
    model = model_type(Settings(llm_input_text_limit=budget, llm_video_body_input_text_limit=body_budget,
                                 llm_section_concurrency=concurrency))
    coordinator = DetailedVideoGeneration("v4", model, model.settings, tmp_path, evidence or sources(), duration,
                                 asyncio.Event(), lambda: None, lambda stage: None, {})
    return coordinator, model


def test_early_slide_follows_matching_speech_without_copying_into_previous_body(tmp_path):
    from app.videos.model_input import pack_chapter_material

    evidence = [
        dict(id="a", kind="speech", start_seconds=0, end_seconds=12, text="机会留给到场的人"),
        dict(id="b", kind="frame", start_seconds=10, end_seconds=70,
             text="Showing up does not mean pushing\n画面独有的注释\nWhat it points to is steadiness"),
        dict(id="c", kind="speech", start_seconds=12.5, end_seconds=22, text="showing up does not mean pushing yourself"),
        dict(id="d", kind="speech", start_seconds=22, end_seconds=70, text="what it points to is steadiness."),
    ]
    coordinator, _ = flow(tmp_path, evidence=evidence, duration=70)
    outline = {"chapters": plan([coordinator.anchors[0], coordinator.anchors[2]])}
    first, second = coordinator.assign(outline)
    assert first["end_seconds"] == second["start_seconds"] == 10
    assert "独有" not in pack_chapter_material(first)[0]["primary"]
    assert pack_chapter_material(second)[0]["primary"].count("独有") == 1
    assert [e["id"] for e in second["primary"]] == ["E2", "E3", "E4"]


@pytest.mark.parametrize("case", ["one_line", "previous_speech", "same_time", "brief_overlap"])
def test_ambiguous_slide_keeps_planned_boundary(case):
    from app.videos.model_input import align_slide_starts

    text = "每一天只做一点点\n长期反复练习更重要"
    evidence = [
        dict(id="a", kind="speech", start_seconds=0, end_seconds=9,
             text=text if case == "previous_speech" else "先讲机会"),
        dict(id="b", kind="frame", start_seconds=10, end_seconds=13 if case == "brief_overlap" else 30,
             text=text.splitlines()[0] if case == "one_line" else text),
        dict(id="c", kind="speech", start_seconds=12, end_seconds=30, text=text),
    ]
    if case == "same_time":
        evidence.insert(1, dict(id="d", kind="speech", start_seconds=10, end_seconds=11, text="上一章的结论"))
    starts = [(0, 0), (12, 1)]
    align_slide_starts(starts, evidence, [item["start_seconds"] for item in evidence], 30)
    assert starts == [(0, 0), (12, 1)]


def body_request_characters(coordinator, chapters, summary="主题", strategy=WRITING_STRATEGY):
    model = coordinator.model
    payload = coordinator.input_payload("chapters", {"chapters": chapters, "video_summary": summary,
                                                     "writing_strategy": strategy})
    return model.input_characters("chapters", payload) + model.repair_input_reserve


def test_short_material_plans_once_without_merge(tmp_path):
    coordinator, model = flow(tmp_path, evidence=sources(2, 2))
    asyncio.run(coordinator.planning())
    assert [op for op, _ in model.inputs] == ["outline"]


def test_many_short_chapters_use_one_batch_without_losing_structure(tmp_path):
    coordinator, model = flow(tmp_path, evidence=sources(8, 1))
    chapters = coordinator.assign({"writing_strategy": WRITING_STRATEGY, "chapters": plan(coordinator.anchors), "video_summary": "主题"})
    drafts = asyncio.run(coordinator.writing(chapters, "主题", WRITING_STRATEGY))
    assert [len(payload["chapters"]) for operation, payload in model.inputs] == [8]
    assert [chapter["chapter_id"] for chapter in drafts] == [chapter["chapter_id"] for chapter in chapters]


def test_planning_character_limit_includes_prompt_before_any_request(tmp_path):
    original = sources(1, 1)
    original[0]["text"] = "中" * 15000
    coordinator, model = flow(tmp_path, evidence=original, budget=1000)
    model.settings.summary_prompt = "用中文梳理主题。" * 1000
    with pytest.raises(AppError) as error:
        asyncio.run(coordinator.planning())
    assert error.value.code == "model_input_budget" and not model.inputs


@pytest.mark.parametrize("critical", [False, True])
@pytest.mark.parametrize("failure", ["invalid_quote", "network", "invalid_source"])
def test_bad_auxiliary_quote_keeps_body_and_only_verified_quote_is_exported(tmp_path, critical, failure):
    class Model(PlannerModel):
        async def generate(self, operation, payload, validate):
            if operation == "chapters":
                value = await super().generate(operation, payload, validate)
                value["chapters"][0]["issues"] = [{"kind": "source_issue", "quote": "并不存在的引文",
                    "reason": "这个事实尚无法确认", "critical": critical,
                    "evidence_ids": ["missing" if failure == "invalid_source" else "E1"]}]
                return value
            if operation == "issue_quotes":
                assert list(tmp_path.glob("blocks-v6-chapter-*.json"))
                raise AppError("model_network_error" if failure == "network" else "invalid_model_output", "模拟失败")
            return await super().generate(operation, payload, validate)
    coordinator, _ = flow(tmp_path, Model, sources(1, 2))
    result = asyncio.run(coordinator.run())
    assert result["chapters"][0]["markdown"] == "窗口在慢启动阶段增长。"
    assert len(result["source_issues"]) == int(critical)
    if critical:
        assert result["source_issues"][0]["quote"] is None
        assert result["source_issues"][0]["evidence_ids"] == ["source-0"]
    for export in (notes_text, notes_markdown):
        text = export("视频", 30, result)
        assert "并不存在的引文" not in text and "需核查" not in text
        assert ("这个事实尚无法确认" in text) == critical


@pytest.mark.parametrize("excess,expected", [(0, [5]), (1, [3, 2])])
def test_batching_splits_on_actual_input_characters(tmp_path, monkeypatch, excess, expected):
    coordinator, model = flow(tmp_path, evidence=sources(5, 10), budget=24000, concurrency=1)
    coordinator.video_title = "验证标题也是正文输入"
    model.settings.summary_prompt = "按内容脉络组织笔记。"
    chapters = coordinator.assign({"writing_strategy": WRITING_STRATEGY, "chapters": plan(coordinator.anchors), "video_summary": "主题"})
    monkeypatch.setitem(model.settings.llm_output_tokens, "chapters", 2500)
    limit = body_request_characters(coordinator, chapters) - excess
    model.settings.llm_video_body_input_text_limit = limit
    assert limit < model.settings.llm_input_text_limit
    asyncio.run(coordinator.writing(chapters, "主题", WRITING_STRATEGY))
    batches = [p["chapters"] for op, p in model.inputs if op == "chapters"]
    assert list(map(len, batches)) == expected
    assert all(body_request_characters(coordinator, batch) <= limit for batch in batches)


@pytest.mark.parametrize("concurrency,expected", [(1, [6, 6]), (3, [4, 4, 4])])
def test_balanced_batches_use_parallel_slots_and_keep_chapter_order(tmp_path, concurrency, expected):
    all_started, later_finished = asyncio.Event(), asyncio.Event()
    sizes, finished = [], []

    class Model(PlannerModel):
        async def generate(self, operation, payload, validate):
            first = payload["chapters"][0]["chapter_id"]
            sizes.append(len(payload["chapters"]))
            if concurrency > 1:
                if len(sizes) == concurrency:
                    all_started.set()
                await all_started.wait()
                if first == "C1":
                    await later_finished.wait()
            value = await super().generate(operation, payload, validate)
            finished.append(first)
            later_finished.set()
            return value

    evidence = sources(12, 100)
    for index, item in enumerate(evidence):
        item.update(start_seconds=index * 75, end_seconds=index * 75 + 1)
    coordinator, model = flow(tmp_path, Model, evidence, concurrency=concurrency, duration=900)
    chapters = coordinator.assign({"chapters": plan(coordinator.anchors)})
    limit = body_request_characters(coordinator, chapters[:7])
    model.settings.llm_video_body_input_text_limit = limit

    async def run():
        return await asyncio.wait_for(coordinator.writing(chapters, "主题", WRITING_STRATEGY), 2)

    drafts = asyncio.run(run())
    assert sizes == expected
    assert (finished[0] == "C1") == (concurrency == 1)
    assert [chapter["chapter_id"] for chapter in drafts] == [chapter["chapter_id"] for chapter in chapters]
    assert all(body_request_characters(coordinator, payload["chapters"]) <= limit for _, payload in model.inputs)


def test_idle_slots_do_not_split_off_small_batches_for_one_large_chapter(tmp_path):
    evidence = sources(5, 30)
    evidence[0]["text"] *= 10
    for index, item in enumerate(evidence):
        item.update(start_seconds=index * 75, end_seconds=index * 75 + 1)
    coordinator, model = flow(tmp_path, evidence=evidence, concurrency=4, duration=375)
    chapters = coordinator.assign({"chapters": plan(coordinator.anchors)})
    model.settings.llm_video_body_input_text_limit = body_request_characters(coordinator, chapters[:1])

    asyncio.run(coordinator.writing(chapters, "主题", WRITING_STRATEGY))

    assert [[c["chapter_id"] for c in payload["chapters"]] for _, payload in model.inputs] == [
        ["C1"], ["C2", "C3", "C4", "C5"]]


def test_prepared_facts_are_reduced_for_smaller_body_limit_and_reused(tmp_path):
    fail_body = True
    source_text = "原文保留条件。"
    compact_fact = {"text": "再次提取保留条件。"}
    issue = {"kind": "source_issue", "quote": source_text, "reason": "适用条件尚不明确", "evidence_ids": ["E1"]}

    class Model(PlannerModel):
        async def generate(self, operation, payload, validate):
            if operation == "extract":
                if "writing_strategy" in payload:
                    value = {"facts": [compact_fact], "issues": []}
                else:
                    fact = {"text": f"规划事实{len(self.inputs)}。" * 220}
                    value = {"facts": [fact], "issues": [issue] if not self.inputs else []}
                self.inputs.append((operation, deepcopy(payload)))
                return validate(value)
            if operation == "chapters" and fail_body:
                self.inputs.append((operation, deepcopy(payload)))
                raise AppError("model_network_error", "模拟正文请求中断")
            return await super().generate(operation, payload, validate)

    evidence = sources(1, 1)
    evidence[0]["text"] = source_text * 3300
    body_limit = 3000
    coordinator, model = flow(tmp_path, Model, evidence, concurrency=1, body_budget=body_limit)
    with pytest.raises(AppError) as failure:
        asyncio.run(coordinator.run())
    assert failure.value.code == "model_network_error"

    operations = [operation for operation, _ in model.inputs]
    outline_index = operations.index("outline")
    assert outline_index > 1 and set(operations[:outline_index]) == {"extract"}
    body_extracts = operations[outline_index + 1:-1]
    assert len(body_extracts) > 1 and set(body_extracts) == {"extract"}
    sent_facts = []
    for operation, payload in model.inputs:
        if operation == "extract" and "writing_strategy" in payload:
            assert payload["writing_strategy"] == WRITING_STRATEGY
            assert "primary" not in payload["chapter"]
            sent_facts.extend(fact["text"] for fact in payload["chapter"]["facts"])
        limit = body_limit if "writing_strategy" in payload else model.settings.llm_input_text_limit
        assert model.input_characters(operation, payload) + model.repair_input_reserve <= limit
    assert "".join(sent_facts) == "".join(fact["text"] for fact in coordinator.prepared["facts"])
    chapters = coordinator.assign({"chapters": plan(coordinator.anchors)})
    prepared = [{key: value for key, value in chapter.items() if key != "primary"} for chapter in chapters]
    assert body_request_characters(coordinator, prepared) > body_limit

    fail_body = False
    coordinator, model = flow(tmp_path, Model, evidence, concurrency=1, body_budget=body_limit)
    result = asyncio.run(coordinator.run())
    assert [operation for operation, _ in model.inputs] == ["chapters", "overview"]
    body = model.inputs[0][1]["chapters"][0]
    assert body["facts"] and all(fact == compact_fact for fact in body["facts"])
    assert body["time_ranges"] == [{"start_seconds": 0, "end_seconds": 30}]
    assert result["chapters"][0]["evidence_ids"] == ["source-0"]
    assert result["source_issues"][0]["evidence_ids"] == ["source-0"]
    assert result["source_issues"][0]["quote"] == source_text


def test_actual_batch_truncation_splits_without_rewriting_saved_chapters(tmp_path):
    class Model(PlannerModel):
        async def generate(self, operation, payload, validate):
            if operation == "chapters" and len(payload["chapters"]) > 1:
                self.inputs.append((operation, deepcopy(payload)))
                raise AppError("model_output_truncated", "截断")
            return await super().generate(operation, payload, validate)
    coordinator, model = flow(tmp_path, Model, sources(5, 2))
    chapters = coordinator.assign({"writing_strategy": WRITING_STRATEGY, "chapters": plan(coordinator.anchors), "video_summary": "内容"})
    result = asyncio.run(coordinator.writing(chapters, "内容", WRITING_STRATEGY))
    assert len(result) == 5 and [c["chapter_id"] for c in result] == ["C1", "C2", "C3", "C4", "C5"]
    count = len(model.inputs)
    assert asyncio.run(coordinator.writing(chapters, "内容", WRITING_STRATEGY)) == result and len(model.inputs) == count
    assert all(payload["video_summary"] == "内容" for operation, payload in model.inputs if operation == "chapters")


def test_body_batches_share_summary_and_strategy_and_include_both_in_checkpoint(tmp_path):
    coordinator, model = flow(tmp_path, evidence=sources(7, 15), concurrency=1)
    chapters = coordinator.assign({"writing_strategy": WRITING_STRATEGY, "chapters": plan(coordinator.anchors), "video_summary": "主题"})
    summary = "比较各模型的整体表现，技术细节服务于主要结论。"
    model.settings.llm_video_body_input_text_limit = body_request_characters(coordinator, chapters, summary) - 50
    result = asyncio.run(coordinator.writing(chapters, summary, WRITING_STRATEGY))
    assert len(model.inputs) == 2
    for operation, payload in model.inputs:
        assert operation == "chapters" and payload["video_summary"] == summary
        assert payload["writing_strategy"] == WRITING_STRATEGY
        assert all({"video_summary", "writing_strategy"}.isdisjoint(chapter) for chapter in payload["chapters"])
        sent = json.loads(model.messages(operation, payload)[-1]["content"])
        assert sent["video_summary"] == summary and sent["writing_strategy"] == WRITING_STRATEGY
        assert model.input_characters(operation, payload) == message_characters(model.messages(operation, payload))
    calls = model.calls
    assert asyncio.run(coordinator.writing(chapters, summary, WRITING_STRATEGY)) == result and model.calls == calls
    asyncio.run(coordinator.writing(chapters, "不同的主题方向", WRITING_STRATEGY))
    assert model.calls == calls + 2
    asyncio.run(coordinator.writing(chapters, summary, "侧重区分模型适用的样本条件。"))
    assert model.calls == calls + 4
    assert asyncio.run(coordinator.writing(chapters, summary, WRITING_STRATEGY)) == result and model.calls == calls + 4


@pytest.mark.parametrize("partial", [False, True])
def test_nested_split_markers_resume_without_repeating_truncated_batches(tmp_path, partial):
    requests, pause = [], True
    class Model(PlannerModel):
        async def generate(self, operation, payload, validate):
            nonlocal pause
            if operation == "chapters":
                ids = tuple(c["chapter_id"] for c in payload["chapters"])
                requests.append((ids, payload["video_summary"]))
                if partial and len(ids) == 6:
                    draft = {"chapter_id": ids[0], "summary": "已保存正文。", "markdown": "已保存正文。", "issues": []}
                    await validate.accept(validate.validate_chapter(draft))
                if len(ids) > 1:
                    raise AppError("model_output_truncated", "测试截断")
                if pause:
                    pause = False
                    raise TaskPaused()
            return await super().generate(operation, payload, validate)
    coordinator, _ = flow(tmp_path, Model, sources(6, 1), concurrency=1)
    chapters = coordinator.assign({"writing_strategy": WRITING_STRATEGY, "chapters": plan(coordinator.anchors), "video_summary": "主题"})
    with pytest.raises(TaskPaused):
        asyncio.run(coordinator.writing(chapters, "主题", WRITING_STRATEGY))
    truncated = {ids for ids, _ in requests if len(ids) > 1}
    assert len(truncated) >= 2
    before = len(requests)
    result = asyncio.run(coordinator.writing(chapters, "主题", WRITING_STRATEGY))
    assert len(result) == 6
    assert not truncated.intersection(ids for ids, _ in requests[before:])
    if partial:
        assert result[0]["markdown"] == "已保存正文。"
        assert requests[before][0] == ("C2",)
        assert all("C1" not in ids for ids, _ in requests[before:])
    assert all(summary == "主题" for _, summary in requests)
    before = len(requests)
    asyncio.run(coordinator.writing(chapters, "新的主题", WRITING_STRATEGY))
    assert len(requests) > before and all(summary == "新的主题" for _, summary in requests[before:])


def test_minor_quote_repair_success_keeps_source_without_resending_body(tmp_path):
    class Model(PlannerModel):
        async def generate(self, operation, payload, validate):
            if operation == "chapters":
                value = await super().generate(operation, payload, validate)
                value["chapters"][0]["issues"] = [{"kind": "source_issue", "quote": "改写文字", "reason": "名称不清",
                    "evidence_ids": ["E1"], "critical": False}]
                return value
            if operation == "issue_quotes":
                self.inputs.append((operation, deepcopy(payload)))
                assert "markdown" not in json.dumps(payload)
                return validate({"repairs": [{"chapter_id": "C1", "block_index": 0, "quote": "完整材料"}]})
            return await super().generate(operation, payload, validate)
    coordinator, model = flow(tmp_path, Model, sources(1, 2))
    result = asyncio.run(coordinator.run())
    assert result["source_issues"][0]["quote"] == "完整材料"
    count = len(model.inputs)
    assert asyncio.run(coordinator.run()) == result and len(model.inputs) == count


def test_stop_during_quote_repair_preserves_body_checkpoint(tmp_path):
    started, cancelled = asyncio.Event(), []
    class Model(PlannerModel):
        async def generate(self, operation, payload, validate):
            if operation == "chapters":
                value = await super().generate(operation, payload, validate)
                value["chapters"][0]["issues"] = [{"kind": "source_issue", "quote": "改写文字", "reason": "名称不清",
                                                   "evidence_ids": ["E1"], "critical": True}]
                return value
            if operation == "issue_quotes":
                started.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    cancelled.append(operation)
                    raise
            return await super().generate(operation, payload, validate)
    coordinator, _ = flow(tmp_path, Model, sources(1, 2))
    async def run():
        task = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(started.wait(), 1)
        coordinator.stop.set()
        with pytest.raises(TaskPaused):
            await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert cancelled == ["issue_quotes"]
    saved = json.loads(next(tmp_path.glob("blocks-v6-chapter-*.json")).read_text(encoding="utf-8"))
    assert saved["markdown"] == "窗口在慢启动阶段增长。"
    assert not list(tmp_path.glob("blocks-v6-overview-*.json"))
