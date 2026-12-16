"""给真实共用队列注入领取故障，检查任务 API、调用次数及草稿。"""
import sqlite3
import threading
import pytest

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db import DocumentTask, Task
from app.documents.model import DocumentModelClient
from .conftest import upload
from .fakes import FakeModel, FakeRecognizer


@pytest.fixture(params=["video", "document"])
def queued(request, app, client, video_file):
    kind = request.param
    calls = []

    class Model(FakeModel):
        async def generate(self, operation, payload, validate):
            calls.append(operation)
            return await super().generate(operation, payload, validate)

    class DocumentModel(DocumentModelClient, Model):
        pass

    client.put("/api/v1/settings/model", json={"token": "fake-recovery-key"})
    if kind == "video":
        row = upload(client, video_file)
        pipeline, table, control = app.state.pipeline, Task, "tasks"
        pipeline.recognizer_factory, pipeline.model_factory = FakeRecognizer, Model
    else:
        row = client.post("/api/v1/documents", files={"file": ("queue.txt", b"queue recovery")}).json()
        pipeline, table, control = app.state.document_pipeline, DocumentTask, "document-tasks"
        pipeline.model_factory = DocumentModel
    response = client.post(f'/api/v1/{kind}s/{row["id"]}/analyses', json={"note_style": "concise"})
    assert response.status_code == 202
    identifier = response.json()["task_id"]
    return kind, table, pipeline, identifier, f"/api/v1/{control}/{identifier}", calls


def busy():
    return OperationalError("SELECT ...", (), sqlite3.OperationalError("database is locked"))


def fail_reads(monkeypatch, worker, table, identifier, faults):
    original = Session.get
    failures = []

    def get(self, entity, key, *args, **kwargs):
        if (threading.current_thread() is worker.thread and entity is table and key == identifier
                and len(failures) < len(faults)):
            fault = faults[len(failures)]
            failures.append(fault)
            raise fault
        return original(self, entity, key, *args, **kwargs)

    monkeypatch.setattr(Session, "get", get)
    return failures


def drain(worker):
    with worker.pending.all_tasks_done:
        assert worker.pending.all_tasks_done.wait_for(lambda: not worker.pending.unfinished_tasks, timeout=8)
    assert worker.thread.is_alive()


def test_transient_read_rechecks_once_without_duplicate_generation(app, client, queued, monkeypatch):
    kind, table, _, identifier, url, calls = queued
    worker = app.state.worker
    failures = fail_reads(monkeypatch, worker, table, identifier, [busy(), busy()])
    worker.start()
    try:
        drain(worker)
        state = client.get(url).json()
        assert state["status"] == "succeeded", state["error"]
        assert state["attempts"] == 1 and len(failures) == 2
        assert calls == ["concise"]
    finally:
        worker.stop()


@pytest.mark.parametrize("temporary", [True, False])
def test_read_failure_finishes_visibly_with_original_draft(app, client, queued, monkeypatch, temporary):
    kind, table, _, identifier, url, calls = queued
    worker = app.state.worker
    draft = {"complete": False, "chapters": [{"title": "已完成章节"}], "notes_revision": 4}
    with app.state.sessions.begin() as session:
        session.get(table, identifier).result = draft
    faults = [busy() for _ in range(5)] if temporary else [RuntimeError("not a transient error")]
    failures = fail_reads(monkeypatch, worker, table, identifier, faults)
    worker.start()
    try:
        drain(worker)
        response = client.get(url)
        assert response.status_code == 200
        state = response.json()
        assert state["status"] == "failed" and state["attempts"] == 1
        assert len(failures) == (3 if temporary else 1) and not calls
        error = state["error"]
        assert error["code"] == "worker_failed" and error["reason"] == "claim_read_failed"
        assert error["error_id"] and state["activity"]["final_error"] == error
        assert state["activity"]["history"][-1]["error"] == error
        log = app.state.diagnostics.directory / error["log_file"].split("/")[-1]
        assert error["error_id"] in log.read_text(encoding="utf-8")
        with app.state.sessions() as session:
            assert session.get(table, identifier).result == draft
    finally:
        worker.stop()
