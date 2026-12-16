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


@pytest.mark.parametrize("action", ["pause", "resume", "shutdown"])
def test_backoff_rechecks_epoch_and_honors_stop(app, client, queued, monkeypatch, action):
    kind, table, pipeline, identifier, url, calls = queued
    worker = app.state.worker
    fail_reads(monkeypatch, worker, table, identifier, [busy()])
    waiting, release = threading.Event(), threading.Event()
    original_wait = worker.stopping.wait

    def wait(timeout):
        waiting.set()
        assert release.wait(5)
        return original_wait(0)

    monkeypatch.setattr(worker.stopping, "wait", wait)
    observed = []
    generate = pipeline.model_factory

    def model(settings):
        observed.append(worker.active)
        return generate(settings)

    monkeypatch.setattr(pipeline, "model_factory", model)
    worker.start()
    try:
        assert waiting.wait(5)
        if action == "shutdown":
            worker.stopping.set()
        else:
            assert client.post(url + "/stop").json()["status"] == "paused"
            if action == "resume":
                assert client.post(url + "/resume").json()["status"] == "queued"
                worker.submit(kind, identifier, 2)
                worker.submit(kind, identifier, 1)
                assert list(worker.pending.queue) == [(kind, identifier, 2)]
        release.set()
        if action == "shutdown":
            worker.stop()
        else:
            drain(worker)
        state = client.get(url).json()
        assert state["status"] == {"shutdown": "queued", "pause": "paused", "resume": "succeeded"}[action]
        assert state["attempts"] == (2 if action == "resume" else 1) and state["error"] is None
        assert observed == ([(kind, identifier, 2)] if action == "resume" else [])
        assert calls == (["concise"] if action == "resume" else [])
    finally:
        release.set()
        worker.stop()


@pytest.mark.parametrize("resume", [False, True])
def test_database_returns_only_final_status_is_retried(app, client, queued, monkeypatch, resume):
    kind, table, _, identifier, url, calls = queued
    worker = app.state.worker
    fail_reads(monkeypatch, worker, table, identifier, [RuntimeError("read failed")])
    save, saved = worker._save_failure, threading.Event()
    errors = []

    def delayed(item, reference):
        errors.append(reference["error_id"])
        if len(errors) == 1:
            raise busy()
        save(item, reference)
        saved.set()

    monkeypatch.setattr(worker, "_save_failure", delayed)
    worker.start()
    try:
        drain(worker)
        assert client.get(url).json()["status"] == "queued"
        worker.submit(kind, identifier, 1)
        if resume:
            assert client.post(url + "/stop").json()["status"] == "paused"
            assert client.post(url + "/resume").json()["status"] == "queued"
        drain(worker)
        assert saved.wait(5)
        assert len(errors) == 2 and errors[0] == errors[1]
        state = client.get(url).json()
        if resume:
            assert state["status"] == "succeeded" and state["attempts"] == 2 and calls == ["concise"]
            assert state["error"] is None
        else:
            assert state["status"] == "failed" and not calls
            assert state["error"]["error_id"] == errors[0]
    finally:
        worker.stop()


def test_claim_commit_ack_lost_is_not_a_read_retry(app, client, queued):
    from sqlalchemy import event
    _, table, _, identifier, url, calls = queued
    worker = app.state.worker
    committed = []

    def lose_ack(session):
        if threading.current_thread() is worker.thread and any(
                isinstance(task, table) and task.id == identifier and task.status == "running"
                for task in session.identity_map.values()):
            committed.append(identifier)
            raise busy()

    event.listen(Session, "after_commit", lose_ack)
    try:
        worker.start()
        drain(worker)
        state = client.get(url).json()
        assert committed == [identifier] and not calls
        assert state["status"] == "failed" and state["error"]["reason"] == "claim_failed"
    finally:
        worker.stop()
        event.remove(Session, "after_commit", lose_ack)


@pytest.mark.parametrize("status", ["running", "stopping", "succeeded"])
def test_dispatch_crash_never_replays_or_overwrites_results(app, client, queued, monkeypatch, status):
    _, table, pipeline, identifier, url, calls = queued
    worker = app.state.worker
    result = {"complete": status == "succeeded", "chapters": [{"title": "保留这一章"}]}

    def crash(task_id, *, shutdown, attempt):
        calls.append(task_id)
        with app.state.sessions.begin() as session:
            task = session.get(table, task_id)
            assert task.attempts == attempt
            task.status, task.result = status, result
        raise busy()

    monkeypatch.setattr(pipeline, "run", crash)
    worker.start()
    try:
        drain(worker)
        assert calls == [identifier]
        state = client.get(url).json()
        assert state["status"] == {"running": "failed", "stopping": "paused", "succeeded": "succeeded"}[status]
        if status == "running":
            assert state["error"]["reason"] == "execution_failed"
        else:
            assert state["error"] is None
        with app.state.sessions() as session:
            assert session.get(table, identifier).result == result
    finally:
        worker.stop()


def test_restart_does_not_rerun_claimed_generation(app, client, queued):
    _, table, pipeline, identifier, url, calls = queued
    worker = app.state.worker
    draft = {"complete": False, "chapters": [{"title": "保留这一章"}]}
    with app.state.sessions.begin() as session:
        task = session.get(table, identifier)
        task.status, task.result = "running", draft
    worker.start()
    try:
        drain(worker)
        state = client.get(url).json()
        assert not calls and state["status"] == "interrupted"
        assert state["error"]["message"] == pipeline.recovery_message
        assert state["error"]["error_id"] == state["activity"]["final_error"]["error_id"]
        with app.state.sessions() as session:
            assert session.get(table, identifier).result == draft
    finally:
        worker.stop()


@pytest.mark.parametrize("action", ["create", "resume", "retry"])
@pytest.mark.parametrize("event_name", ["before_commit", "after_commit"])
def test_api_queue_commit_uncertainty_checks_only_original_ticket(app, client, queued, action, event_name):
    from fastapi.testclient import TestClient
    from sqlalchemy import event
    kind, table, _, identifier, url, calls = queued
    worker = app.state.worker
    assert client.post(url + "/stop").json()["status"] == "paused"
    worker.pending.get_nowait()
    worker.pending.task_done()
    with app.state.sessions.begin() as session:
        task = session.get(table, identifier)
        if action == "retry":
            task.status = "failed"
        source = task.video_id if kind == "video" else task.document_id
    captured = []

    def fail_ack(session):
        if session.in_nested_transaction() or captured:
            return
        for task in session.identity_map.values():
            if isinstance(task, table) and task.status == "queued":
                captured.append((task.id, task.attempts))
                raise busy()

    event.listen(Session, event_name, fail_ack)
    try:
        api = TestClient(app, raise_server_exceptions=False)
        if action == "create":
            response = api.post(f"/api/v1/{kind}s/{source}/analyses", json={"note_style": "concise"})
        else:
            response = api.post(url + "/" + action)
        assert response.status_code == 500
    finally:
        event.remove(Session, event_name, fail_ack)
    assert len(captured) == 1
    task_id, attempt = captured[0]
    assert attempt == (1 if action == "create" else 2)
    assert list(worker.pending.queue) == [(kind, task_id, attempt)]
    # 不跑 start() 的重启扫库，必须由本轮 API 交接完成。
    worker.thread.start()
    try:
        drain(worker)
        with app.state.sessions() as session:
            current = session.get(table, task_id)
            if event_name == "after_commit":
                assert current.status == "succeeded" and calls == ["concise"]
            else:
                assert current is None if action == "create" else current.attempts == 1
                assert not calls
    finally:
        worker.stop()


def test_committed_resume_is_not_swallowed_by_rolled_back_ticket(app, client, queued, monkeypatch):
    kind, _, pipeline, identifier, url, calls = queued
    worker = app.state.worker
    assert client.post(url + "/stop").json()["status"] == "paused"
    original = pipeline.run
    observed = []

    def dispatch(task_id, **kwargs):
        original(task_id, **kwargs)
        if kwargs["attempt"] == 2 and not observed:
            # 回滚票已读到 paused/1，但尚未退出 active。用户的再次提交落库为 queued/2。
            observed.append(worker.active)
            assert client.post(url + "/resume").json()["status"] == "queued"

    monkeypatch.setattr(pipeline, "run", dispatch)
    worker.submit(kind, identifier, 2)
    worker.thread.start()
    try:
        drain(worker)
        assert observed == [(kind, identifier, 2)] and calls == ["concise"]
        assert client.get(url).json()["status"] == "succeeded"
    finally:
        worker.stop()


def test_stop_signal_delivered_after_commit_before_resume_can_start(app, client, queued, monkeypatch):
    kind, table, _, identifier, url, _ = queued
    worker = app.state.worker
    signals = []

    def cancel(which, key):
        acquired = worker.lock.acquire(blocking=False)
        if acquired:
            worker.lock.release()
        with app.state.sessions() as session:
            signals.append((which, key, acquired, session.get(table, key).status))

    monkeypatch.setattr(worker, "cancel", cancel)
    assert client.post(url + "/stop").json()["status"] == "paused"
    assert not signals
    assert client.post(url + "/resume").json()["status"] == "queued"
    with app.state.sessions.begin() as session:
        session.get(table, identifier).status = "running"
    assert client.post(url + "/stop").json()["status"] == "stopping"
    assert signals == [(kind, identifier, False, "stopping")]
