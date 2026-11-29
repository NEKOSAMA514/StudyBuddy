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
    segments = asyncio.run(flow.collect_segments())
    assert [(s["ref"], s["start_seconds"], s["end_seconds"], s["left"], s["right"]) for s in segments] == [
        ("P01", 0, 1801, 0, 3), ("P02", 1801, 1810, 3, 4)]
    second = flow.model.operations[1][1]
    assert second["context"] == segments[0]["video_summary"] and "content_type" not in second
    resumed = make_flow(tmp_path)
    assert asyncio.run(resumed.collect_segments()) == segments
    assert not resumed.model.operations


def test_oversized_simultaneous_sources_keep_their_own_time_and_original_text(tmp_path):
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
            assert "[0.125–2.2 | 语音]" in interval["primary"]
            assert "Fe²⁺" not in interval["primary"]
            return validate({"facts": [{"text": "保留步骤。"}], "issues": []})
        return await original_generate(op, payload, validate)

    flow.model.generate = generate
    segments = asyncio.run(flow.collect_segments())
    assert len(calls) > 2 and calls[-1][0] == "outline"
    assert "[0.125–2.2 | 语音] 保留步骤。" in calls[-1][1]["evidence"]
    assert "[0.125–1.1 | 画面] Fe²⁺ + SCN⁻" in calls[-1][1]["evidence"]
    assert (segments[0]["left"], segments[0]["right"]) == (0, 2)
    assert flow.original["E2"]["text"] == sources[0]["text"]


def test_global_plan_reuses_checkpoint_and_selects_type(tmp_path):
    flow = make_flow(tmp_path)
    segments = asyncio.run(flow.collect_segments())
    plan = asyncio.run(flow.plan_segments(segments))
    assert [(c["chapter_id"], c["source_segment_refs"]) for c in plan["chapters"]] == [("C1", ["P01"]), ("C2", ["P02"])]
    assert plan["content_type"] == CONTENT_TYPES["课程或教材"]
    assert [op for op, _ in flow.model.operations] == ["outline", "outline", "global_outline"]
    assert asyncio.run(flow.plan_segments(segments)) == plan
    assert len(flow.model.operations) == 3


@pytest.mark.parametrize("wrong", [["P01", "P01"], ["X"], []])
def test_global_validation_and_real_repair(tmp_path, wrong):
    import json
    flow = make_flow(tmp_path)
    attempts = []
    async def request(operation, messages):
        attempts.append(messages)
        refs = wrong if len(attempts) == 1 else ["P01"]
        chapter = {"title": "章", "core_question": "问题", "topics": ["观点"], "source_segment_refs": refs}
        return json.dumps({"video_title": "题目", "content_type": "课程或教材", "tags": [], "overview": "导览",
                           "chapters": [chapter, chapter]})
    flow.model.stage_request = request
    payload = {"segments": [{"ref": "P01"}]}
    value = asyncio.run(flow.model.generate_stage("global_outline", payload,
                        lambda v: flow.validate("global_outline", payload, v)))
    assert len(attempts) == 2 and len(value["chapters"]) == 2


def test_overbudget_keeps_segment_checkpoints_without_request(tmp_path):
    from app.errors import AppError
    flow = make_flow(tmp_path)
    segments = asyncio.run(flow.collect_segments())
    segments[0]["video_summary"] = "保留有区分度的独立观点" * 5000
    with pytest.raises(AppError) as err:
        asyncio.run(flow.plan_segments(segments))
    assert err.value.code == "global_input_budget"
    assert all(op == "outline" for op, _ in flow.model.operations)
    assert list(tmp_path.glob("blocks-v5-segment_summary-*.json"))


def test_overview_is_available_when_planning_finishes(tmp_path):
    snapshots = []
    flow = make_flow(tmp_path, publish=snapshots.append)
    result = asyncio.run(flow.run())
    assert snapshots[0]["chapters"] == []
    assert snapshots[0]["title"] == result["title"] and result["title"]
    assert snapshots[0]["tags"] == result["tags"] and result["tags"]
    assert snapshots[0]["overview_paragraphs"] == result["overview_paragraphs"] and len(result["overview_paragraphs"]) == 1
    assert "overview" not in [op for op, _ in flow.model.operations]
