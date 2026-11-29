import asyncio

import pytest

from app.config import Settings
from app.errors import AppError, TaskPaused
from app.videos.notes import notes_markdown, notes_text
from .test_global_video import GlobalModel, make_flow


class ControlledModel(GlobalModel):
    fail_at = None
    control = AppError

    def input_characters(self, operation, payload):
        if operation == "chapters" and len(payload["chapters"]) > 1:
            return 10**8
        return super().input_characters(operation, payload)

    async def generate(self, operation, payload, validate):
        job = payload["chapters"][0]["chapter_id"] if operation == "chapters" else operation
        if self.fail_at == job:
            if self.control is TaskPaused:
                raise TaskPaused()
            raise AppError("model_network_error", "模拟中断")
        return await super().generate(operation, payload, validate)


@pytest.mark.parametrize("stage", ["global_outline", "C1", "overview"])
@pytest.mark.parametrize("stop", [True, False])
def test_retry_only_missing_work(tmp_path, stage, stop):
    snapshots = []
    first = make_flow(tmp_path, model_type=ControlledModel, publish=snapshots.append)
    first.model.fail_at = stage
    first.model.control = TaskPaused if stop else AppError
    with pytest.raises(first.model.control):
        asyncio.run(first.run())
    if stage == "overview":
        assert len(snapshots[-1]["chapters"]) == 2
        assert not snapshots[-1]["complete"]
        for export in (notes_text, notes_markdown):
            assert "可读 2/2 章" in export("样本", 1810, snapshots[-1])
    restored = make_flow(tmp_path, model_type=ControlledModel)
    result = asyncio.run(restored.run())
    calls = [op for op, _ in restored.model.operations]
    assert result["complete"] and result["format_version"] == 5
    assert "outline" not in calls
    assert ("global_outline" in calls) == (stage == "global_outline")
    if stage == "C1":
        assert [payload["chapters"][0]["chapter_id"] for op, payload in restored.model.operations
                if op == "chapters"] == ["C1"]
    if stage == "overview":
        assert calls == ["overview"]


def test_out_of_order_checkpoint_publishes_final_prefix(tmp_path):
    async def exercise():
        saved_second, readable = asyncio.Event(), asyncio.Event()
        snapshots, stages = [], []

        class OutOfOrder(ControlledModel):
            async def generate(self, operation, payload, validate):
                if operation == "global_outline":
                    return validate({"chapters": [{"title": local, "core_question": "问题", "topics": ["内容"],
                                                   "local_item_ids": [local]} for local in ["L3", "L2", "L1"]]})
                if operation == "chapters":
                    chapter = payload["chapters"][0]["chapter_id"]
                    if chapter == "C1":
                        await saved_second.wait()
                    elif chapter == "C3":
                        await readable.wait()
                return await super().generate(operation, payload, validate)

        def update(stage):
            stages.append(stage)
            if stage == "summarizing:1/3":
                assert list(tmp_path.glob("blocks-v5-chapter-*.json"))
                assert not snapshots
                saved_second.set()

        def publish(result):
            ids = [c["chapter_id"] for c in result["chapters"]]
            snapshots.append(ids)
            if ids == ["C1", "C2"]:
                readable.set()
                assert result["published_chapters"] == 2
                assert result["chapters"][0]["time_ranges"][0]["start_seconds"] == 1801

        flow = make_flow(tmp_path, model_type=OutOfOrder, publish=publish, update=update)
        result = await asyncio.wait_for(flow.run(), 5)
        assert snapshots == [["C1", "C2"], ["C1", "C2", "C3"]]
        assert [c["title"] for c in result["chapters"]] == ["L3", "L2", "L1"]
        assert stages.index("global_planning") < stages.index("summarizing:0/3") < stages.index("finalizing")
    asyncio.run(exercise())


def test_raised_global_budget_reuses_local_inputs_and_leaves_writing_limit(tmp_path):
    class LargeGlobalPlan(GlobalModel):
        def __init__(self, settings):
            super().__init__(settings)
            self.limits = []

        def input_characters(self, operation, payload):
            if operation == "global_outline":
                return 7000
            return super().input_characters(operation, payload)

        async def generate(self, operation, payload, validate):
            self.limits.append((operation, self.settings.llm_input_text_limit))
            return await super().generate(operation, payload, validate)

    settings = Settings(llm_input_text_limit=6000)
    first = make_flow(tmp_path, model_type=LargeGlobalPlan, settings=settings)
    with pytest.raises(AppError) as exc:
        asyncio.run(first.run())
    assert exc.value.code == "global_input_budget"
    assert first.model.limits == [("outline", 6000), ("outline", 6000)]
    local_paths = list(tmp_path.glob("blocks-v5-outline-*.json"))

    resumed = make_flow(tmp_path, model_type=LargeGlobalPlan, settings=settings, global_input_limit=8000)
    result = asyncio.run(resumed.run())
    assert result["complete"]
    assert resumed.model.limits == [("global_outline", 8000), ("chapters", 6000), ("overview", 6000)]
    assert set(tmp_path.glob("blocks-v5-outline-*.json")) == set(local_paths)
    assert resumed.model.settings is resumed.settings is settings


def test_requires_ownership_of_all_original_evidence_before_writing(tmp_path):
    flow = make_flow(tmp_path)
    collect = flow.collect_local_items

    async def omit_source():
        guides, items = await collect()
        items[0]["evidence_ids"] = ["a"]
        return guides, items

    flow.collect_local_items = omit_source
    with pytest.raises(AppError) as exc:
        asyncio.run(flow.run())
    assert exc.value.code == "invalid_evidence"
    assert all(op not in {"chapters", "overview"} for op, _ in flow.model.operations)


def test_partial_issues_publish_with_body_and_keep_grounded_repair_on_resume(tmp_path):
    class IssuesModel(ControlledModel):
        async def generate(self, operation, payload, validate):
            if operation == "issue_quotes":
                self.operations.append((operation, payload))
                repair, = payload["repairs"]
                assert repair["quote"] == "误引前文"
                return validate({"repairs": [{"chapter_id": repair["chapter_id"], "block_index": repair["block_index"],
                                              "quote": "前文里的明确条件"}]})
            if operation == "chapters" and payload["chapters"][0]["chapter_id"] == "C1":
                payload["chapters"][0]["issues"] = [
                    {"kind": "source_issue", "quote": "最初的说法", "reason": "核对首段", "evidence_ids": ["E1"]},
                    {"kind": "source_issue", "quote": "误引前文", "reason": "核对条件", "evidence_ids": ["E2", "E3"]},
                ]
            return await super().generate(operation, payload, validate)

    sources = [{"id": id_, "kind": "speech", "start_seconds": time, "end_seconds": time + .5, "text": line}
               for id_, time, line in [("a", 2, "最初的说法"), ("b", 8, "前文里的明确条件"), ("c", 20, "本章新描述"),
                                       ("d", 1801, "结尾补充")]]
    snapshots = []
    flow = make_flow(tmp_path, model_type=IssuesModel, sources=sources, publish=snapshots.append)
    flow.model.fail_at = "overview"
    with pytest.raises(AppError):
        asyncio.run(flow.run())
    first = snapshots[0]
    assert first["published_chapters"] == 1
    assert [issue["quote"] for issue in first["source_issues"]] == ["最初的说法", None]
    assert first["evidence_ids"] == ["a", "c"]
    assert "b" in first["source_ids"]
    repaired = snapshots[-1]["source_issues"][-1]
    assert repaired["quote"] == "前文里的明确条件"
    assert repaired["evidence_ids"] == ["b", "c"]
    assert [part["start_seconds"] for part in repaired["time_ranges"]] == [8, 20]

    resumed_snapshots = []
    restored = make_flow(tmp_path, model_type=IssuesModel, sources=sources, publish=resumed_snapshots.append)
    result = asyncio.run(restored.run())
    assert [op for op, _ in restored.model.operations] == ["overview"]
    assert result["source_issues"] == snapshots[-1]["source_issues"] == resumed_snapshots[0]["source_issues"]
