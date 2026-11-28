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


@pytest.mark.parametrize("times", [[7], [2, 5], [2, 8, 8], [2, 8, 2]])
def test_reject_invented_or_unsorted_local_times(tmp_path, times):
    flow = make_flow(tmp_path)
    with pytest.raises(ValueError):
        flow.validate("outline", {"evidence": flow.evidence}, {
            "video_summary": "摘要", "content_type": CONTENT_TYPES["课程或教材"],
            "local_items": [{"start_seconds": s, "topic": "主题", "summary": "说明"} for s in times]})
