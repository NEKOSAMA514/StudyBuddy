import asyncio
from copy import deepcopy

import pytest

from app.analysis.content_types import CONTENT_TYPES
from app.config import Settings
from app.videos.global_notes import GlobalVideoGeneration
from .fakes import FakeModel


class GlobalModel(FakeModel):
    def __init__(self, settings):
        super().__init__(settings)
        self.operations = []

    async def generate(self, operation, payload, validate):
        self.operations.append((operation, deepcopy(payload)))
        if operation == "outline":
            times = dict.fromkeys(item["start_seconds"] for item in payload["evidence"])
            return validate({"video_summary": "介绍三个议题", "content_type": CONTENT_TYPES["课程或教材"],
                             "local_items": [{"topic": "求职" if i != 1 else "独立问题", "summary": f"观点及理由 {i}",
                                              "start_seconds": t} for i, t in enumerate(times)]})
        if operation == "global_outline":
            ids = [row.split(" | ")[0] for row in payload["index"].splitlines()]
            groups = [ids[::2], ids[1::2]]
            return validate({"chapters": [{"title": "问题" + group[0], "core_question": "原因", "topics": ["解释"],
                                           "local_item_ids": group} for group in groups if group]})
        return await super().generate(operation, payload, validate)


def make_flow(folder, *, model_type=GlobalModel, settings=None, sources=None, **kwargs):
    model = model_type(settings or Settings())
    evidence = sources or [{"id": key, "kind": kind, "start_seconds": t, "end_seconds": t + .5, "text": key}
                           for key, kind, t in [("a", "speech", 2), ("b", "frame", 2), ("c", "speech", 8),
                                                ("d", "speech", 1801)]]
    return GlobalVideoGeneration("global-test", model, model.settings, folder, evidence, 1810,
                                 asyncio.Event(), lambda: None, kwargs.pop("update", lambda s: None), {}, **kwargs)


def test_ordered_local_sources_and_resume(tmp_path):
    flow = make_flow(tmp_path)
    guides, items = asyncio.run(flow.collect_local_items())
    assert len(guides) == 2
    assert [(i["id"], i["start_seconds"], i["end_seconds"], i["evidence_ids"]) for i in items] == [
        ("L1", 0, 8, ["a", "b"]), ("L2", 8, 1801, ["c"]), ("L3", 1801, 1810, ["d"])]
    assert flow.model.operations[1][1]["content_type"] == CONTENT_TYPES["课程或教材"]
    resumed = make_flow(tmp_path)
    assert asyncio.run(resumed.collect_local_items()) == (guides, items)
    assert not resumed.model.operations


def test_oversized_simultaneous_sources_keep_their_own_time_speaker_and_original_ids(tmp_path):
    import json
    sources = [{"id": "raw-speech", "kind": "speech", "start_seconds": 0.125, "end_seconds": 2.2,
                "speaker": "甲", "text": "甲讲解步骤。" * 3500},
               {"id": "raw-frame", "kind": "frame", "start_seconds": 0.125, "end_seconds": 1.1,
                "text": "Fe²⁺ + SCN⁻"}]
    flow = make_flow(tmp_path, sources=sources, settings=Settings(llm_input_text_limit=5000))
    calls = []
    original_generate = flow.model.generate

    async def generate(op, payload, validate):
        sent = json.loads(flow.model.messages(op, payload)[-1]["content"])
        calls.append((op, sent))
        if op == "extract":
            interval, = sent["chapter"]["material_ranges"]
            assert "[0.125–2.2 | 语音 | 甲]" in interval["primary"]
            assert "Fe²⁺" not in interval["primary"]
            return validate({"facts": [{"text": "保留步骤。"}], "issues": []})
        return await original_generate(op, payload, validate)

    flow.model.generate = generate
    _, items = asyncio.run(flow.collect_local_items())
    assert len(calls) > 2 and calls[-1][0] == "outline"
    assert "[0.125–2.2 | 语音 | 甲] 保留步骤。" in calls[-1][1]["evidence"]
    assert "[0.125–1.1 | 画面] Fe²⁺ + SCN⁻" in calls[-1][1]["evidence"]
    assert items[0]["evidence_ids"] == ["raw-frame", "raw-speech"]
    assert flow.original["E2"]["text"] == sources[0]["text"]


@pytest.mark.parametrize("times", [[7], [2, 5], [2, 8, 8], [2, 8, 2]])
def test_reject_invented_or_unsorted_local_times(tmp_path, times):
    flow = make_flow(tmp_path)
    with pytest.raises(ValueError):
        flow.validate("outline", {"evidence": flow.evidence}, {
            "video_summary": "摘要", "content_type": CONTENT_TYPES["课程或教材"],
            "local_items": [{"start_seconds": s, "topic": "主题", "summary": "说明"} for s in times]})


def test_global_plan_reorders_units_once_and_reuses_checkpoint(tmp_path):
    flow = make_flow(tmp_path)
    guides, units = asyncio.run(flow.collect_local_items())
    plan = asyncio.run(flow.plan_chapters(guides, units))
    assert [(c["chapter_id"], c["local_item_ids"]) for c in plan] == [("C1", ["L1", "L3"]), ("C2", ["L2"])]
    assert [op for op, _ in flow.model.operations] == ["outline", "outline", "global_outline"]
    assert asyncio.run(flow.plan_chapters(guides, units)) == plan
    assert len(flow.model.operations) == 3


@pytest.mark.parametrize("wrong", [["L1"], ["L1", "L1"], ["L1", "X"], []])
def test_global_validation_and_real_repair(tmp_path, wrong):
    import json
    flow = make_flow(tmp_path)
    flow.local_ids = ["L1", "L2"]
    attempts = []
    async def request(operation, messages):
        attempts.append(messages)
        ids = wrong if len(attempts) == 1 else flow.local_ids
        return json.dumps({"chapters": [{"title": "章", "core_question": "问题", "topics": ["观点"], "local_item_ids": ids}]})
    flow.model.stage_request = request
    payload = {"index": "L1 | 甲\nL2 | 乙"}
    value = asyncio.run(flow.model.generate_stage("global_outline", payload,
                        lambda v: flow.validate("global_outline", payload, v)))
    assert len(attempts) == 2 and value["chapters"][0]["local_item_ids"] == flow.local_ids


def test_global_overbudget_keeps_local_checkpoints_without_request(tmp_path):
    from app.errors import AppError
    flow = make_flow(tmp_path)
    guides, units = asyncio.run(flow.collect_local_items())
    for item in units:
        item["summary"] = "保留有区分度的独立观点" * 5000
    with pytest.raises(AppError) as err:
        asyncio.run(flow.plan_chapters(guides, units))
    assert err.value.code == "global_input_budget"
    assert all(op == "outline" for op, _ in flow.model.operations)
    assert list(tmp_path.glob("blocks-v5-local_items-*.json"))


def test_overview_uses_final_reading_order_and_written_summaries(tmp_path):
    import json
    flow = make_flow(tmp_path)
    chapters = [{"title": name, "core_question": question} for name, question in [("结论", "为什么？"), ("起因", "何时？")]]
    drafts = [{"summary": summary} for summary in ("两处证据支持结论", "起因及最初条件")]
    value = asyncio.run(flow.chapter_overview(chapters, drafts))
    assert value["overview_paragraphs"]
    assert flow.model.operations == [("overview", {"chapter_summaries": [
        {"title": "结论", "core_question": "为什么？", "summary": "两处证据支持结论"},
        {"title": "起因", "core_question": "何时？", "summary": "起因及最初条件"}]})]
    operation, payload = flow.model.operations[0]
    messages = flow.model.messages(operation, payload)
    assert "chapter_summaries" in messages[0]["content"] and "video_summaries" not in messages[0]["content"]
    assert json.loads(messages[-1]["content"]) == payload
    assert asyncio.run(flow.chapter_overview(chapters, drafts)) == value
    assert len(flow.model.operations) == 1


def test_long_chapter_summaries_reduce_in_order(tmp_path):
    flow = make_flow(tmp_path, settings=Settings(llm_input_text_limit=4000))
    chapters = [{"title": str(i), "core_question": "为什么"} for i in range(8)]
    drafts = [{"summary": f"第{i}章。" * 450} for i in range(8)]
    assert asyncio.run(flow.chapter_overview(chapters, drafts))["title"]
    calls = [p["chapter_summaries"] for op, p in flow.model.operations if op == "overview"]
    assert len(calls) > 1
    assert [c["title"] for batch in calls[:-1] for c in batch] == [c["title"] for c in chapters]
