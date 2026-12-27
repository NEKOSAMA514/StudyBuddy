"""Both production pipelines must drain the generation race before the model exits."""
import asyncio
import threading

import pytest

from app.db import DocumentTask, Task
from app.documents.detailed import DetailedDocumentGeneration
from app.errors import DocumentStopped, TaskInterrupted, TaskPaused
from app.videos.detailed import DetailedVideoGeneration
from .test_document_notes import start, upload


@pytest.fixture(params=["video", "document"])
def entry(request, app, client):
    if request.param == "video":
        _, identifier, pipeline, *_ = request.getfixturevalue("generation")
        return pipeline, identifier, Task, DetailedVideoGeneration, "checkpoint", TaskPaused
    identifier = start(client, upload(client))
    return app.state.document_pipeline, identifier, DocumentTask, DetailedDocumentGeneration, "check", DocumentStopped


@pytest.mark.parametrize("case", ["complete", "error", "stop", "both", "shutdown", "cancel"])
def test_generation_lifecycle(entry, app, monkeypatch, caplog, case):
    pipeline, identifier, table, generator, check_name, stop_error = entry
    shutdown = threading.Event()
    exits, cleaned, stop_checks = [], [], []
    failure = ValueError("controlled generator failure")
    usage = {"prompt_tokens": 7, "completion_tokens": 3}
    note = {"title": "受控笔记", "complete": True, "format_version": 4 if table is Task else 1,
            "chapters": [{"chapter_id": "C1", "title": "标题", "markdown": "正文。"}]}

    class ObservedModel(pipeline.model_factory):
        async def __aenter__(self):
            self.owner = asyncio.current_task()
            self.original_tasks = asyncio.all_tasks()
            return self

        async def __aexit__(self, typ, exc, tb):
            # Observe before asyncio.run's own shutdown could mask a leaked waiter.
            exits.append((exc, asyncio.all_tasks() - self.original_tasks, list(cleaned)))

    check = getattr(pipeline, check_name)

    def observed_check(task_id):
        if pipeline.model_control and pipeline.model_control[2].is_set():
            stop_checks.append(task_id)
        return check(task_id)

    async def run(flow):
        flow.model.before_request()
        flow.model.calls += 1
        flow.model.usage_reports += 1
        flow.model.usage.update(usage)
        flow.timings["controlled"] = .25
        try:
            if case == "error":
                raise failure
            if case == "both":
                # Signal and finish in the same loop turn; both are ready at dispatch.
                flow.stop.set()
            if case in {"complete", "both"}:
                return note
            if case == "cancel":
                flow.model.owner.cancel()
            else:
                if case == "shutdown":
                    shutdown.set()
                pipeline.cancel_model(identifier)
            # No fixed sleep: this gate only finishes by cancellation (timeout guards a broken test).
            async with asyncio.timeout(5):
                await asyncio.Event().wait()
        except asyncio.CancelledError:
            drained = asyncio.Event()
            asyncio.get_running_loop().call_soon(drained.set)
            await drained.wait()
            flow.model.cancelled_calls += 1
            raise
        finally:
            cleaned.append(case)

    monkeypatch.setattr(pipeline, "model_factory", ObservedModel)
    monkeypatch.setattr(pipeline, check_name, observed_check)
    monkeypatch.setattr(generator, "run", run)
    with caplog.at_level("INFO", logger="studybuddy"):
        if case == "cancel":
            with pytest.raises(asyncio.CancelledError):
                pipeline.run(identifier, shutdown=shutdown)
        else:
            pipeline.run(identifier, shutdown=shutdown)

    (error, pending, at_exit), = exits
    assert not pending and at_exit == [case]
    assert pipeline.model_control is None
    assert stop_checks == ([identifier] if case in {"stop", "both", "shutdown"} else [])
    if case == "error":
        assert error is failure
    elif case == "complete":
        assert error is None
    else:
        assert type(error) is {"cancel": asyncio.CancelledError, "shutdown": TaskInterrupted}.get(case, stop_error)
    if table is Task:
        meter = [m for m in caplog.messages if f"task={identifier} model_requests=" in m]
        cancelled = int(case in {"stop", "shutdown", "cancel"})
        assert len(meter) == 1 and f"model_requests=1 cancelled={cancelled} usage_reports=1" in meter[0]
    with app.state.sessions() as session:
        task = session.get(table, identifier)
        count = task.config["request_count"] if table is Task else task.request_count
        assert count == 1 and task.timings["controlled"] == .25
        if case == "complete":
            assert (task.status, task.stage) == ("succeeded", "completed")
            assert {key: task.result[key] for key in note} == note
            assert task.result["notes_revision"] == 1 and task.result["usage"] == usage
            if table is Task:
                assert task.result["model_requests"] == count
            else:
                assert task.notes_revision == 1
        else:
            assert task.result is None
            if case != "cancel":
                assert task.status == {"error": "failed", "shutdown": "interrupted"}.get(case, "paused")
