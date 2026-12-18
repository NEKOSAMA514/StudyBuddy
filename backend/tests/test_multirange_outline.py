import asyncio
from copy import deepcopy
import json

import pytest

from app.config import Settings
from app.errors import AppError
from app.videos.detailed import DetailedVideoGeneration
from .fakes import FakeModel, WRITING_STRATEGY


def thematic_plan():
    return {"content_type": "课程或教材", "writing_strategy": WRITING_STRATEGY, "video_summary": "两个主题的讲解与回顾。",
            "chapters": [{"title": "甲", "core_question": "甲是什么？", "topics": ["构成", "案例"],
                          "writing_mode": "知识讲解", "start_anchor_ids": ["S5", "F1", "S3"]},
                         {"title": "乙", "core_question": "乙是什么？", "topics": ["含义", "补充"],
                          "writing_mode": "知识讲解", "start_anchor_ids": ["S1", "S4"]}]}


def setup_flow(folder):
    class Model(FakeModel):
        async def generate(self, operation, payload, validate):
            self.operations.append(operation)
            if operation == "outline":
                return validate(thematic_plan())
            if operation == "chapters":
                self.chapters_sent = json.loads(self.messages(operation, payload)[-1]["content"])["chapters"]
            return await super().generate(operation, payload, validate)

    evidence = [{"id": str(i), "kind": kind, "start_seconds": start, "end_seconds": start + (kind == "speech"),
                 "text": text} for i, (start, kind, text) in enumerate([
                     (2, "speech", "乙主题开场"), (8, "frame", "甲图示"), (8, "speech", "甲主题定义"),
                     (12, "speech", "甲案例"), (20, "speech", "乙回顾"), (30, "speech", "甲的补充")])]
    model = Model(Settings())
    model.operations = []
    flow = DetailedVideoGeneration("topics", model, model.settings, folder, evidence, 45,
                                   asyncio.Event(), lambda: None, lambda _: None, {})
    return flow, model


def test_one_outline_and_one_batch_own_interleaved_material_and_resume(tmp_path):
    flow, model = setup_flow(tmp_path)
    result = asyncio.run(flow.run())
    assert model.operations == ["outline", "chapters", "overview"]
    first, second = result["chapters"]
    assert [(c["title"], c["evidence_ids"]) for c in (first, second)] == [
        ("甲", ["1", "2", "3", "5"]), ("乙", ["0", "4"])]
    assert [[(r["start_seconds"], r["end_seconds"]) for r in c["time_ranges"]] for c in (first, second)] == [
        [(8, 20), (30, 45)], [(2, 8), (20, 30)]]
    assert all("start_seconds" not in c and "end_seconds" not in c for c in (first, second))
    first_primary = [r["primary"] for r in model.chapters_sent[0]["material_ranges"]]
    assert "甲主题定义" in first_primary[0] and "甲案例" in first_primary[0] and "甲的补充" in first_primary[1]
    assert all("乙回顾" not in text for text in first_primary)

    resumed, new_model = setup_flow(tmp_path)
    assert asyncio.run(resumed.run()) == result and new_model.operations == []
    checkpoint, = tmp_path.glob("blocks-v6-segment-*.json")
    saved = json.loads(checkpoint.read_text("utf-8"))
    saved["chapters"][0]["evidence_ids"][-1] = "4"
    checkpoint.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(AppError, match="归属"):
        asyncio.run(resumed.run())
    assert new_model.operations == []


@pytest.mark.parametrize("first,second", [
    (["S2"], ["F1", "S1"]), (["F99"], ["S1"]), (["F1"], ["S4"]), ([], ["S1"])])
def test_rejects_conflicting_invented_missing_and_empty_anchors(tmp_path, first, second):
    flow, _ = setup_flow(tmp_path)
    outline = deepcopy(thematic_plan())
    for chapter, ids in zip(outline["chapters"], (first, second)):
        chapter["start_anchor_ids"] = ids
    with pytest.raises(ValueError):
        flow.validate("outline", {"anchors": flow.anchor_payload(), "evidence": flow.evidence}, outline)
