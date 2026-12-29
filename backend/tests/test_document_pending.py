from dataclasses import replace
from threading import Event

import errno
import httpx
import pytest

from .document_samples import sample


@pytest.fixture(autouse=True)
def isolated_import_dependencies(app, monkeypatch):
    from app.documents import extraction, imports
    settings = app.state.settings_service
    app.state.current_settings.replace(replace(settings.current, llm_key='isolated-note-key'))
    for module in (extraction, imports):
        monkeypatch.setattr(module, 'runtime_ready', lambda _: True)
        monkeypatch.setattr(module, 'model_ready', lambda *_: True)
    create = app.state.document_analyses.create
    monkeypatch.setattr(app.state.document_analyses, 'create', lambda identifier, value, **kw:
        {'task_id':kw['task_id'],'status':'queued'} if 'task_id' in kw else create(identifier, value))


def import_file(client, extension='txt', raw=None):
    response = client.post('/api/v1/documents', data={'defer_extraction':'true'},
                           files={'file':(f'pending.{extension}', sample(extension) if raw is None else raw)})
    assert response.status_code == 201, response.text
    return response.json()


def finish(client, app, identifier, engine='rapidocr'):
    response = client.post(f'/api/v1/documents/{identifier}/extract', json={'parser':'local','ocr_option':engine})
    assert response.status_code == 202, response.text
    app.state.document_imports.executor.submit(lambda:None).result(timeout=10)
    state = client.get(f'/api/v1/documents/{identifier}/extraction').json()
    return state


@pytest.mark.parametrize('extension', ['pdf','docx','ppt','pptx','xlsx','csv','txt','md'])
def test_original_only_until_confirmed_then_background_extraction(client, app, monkeypatch, extension):
    from app.documents import extraction
    original = extraction.extract
    calls = []
    def extract(*args):
        calls.append(args[2].settings.ocr_engine)
        return original(*args)
    monkeypatch.setattr(extraction, 'extract', extract)
    raw = sample(extension)
    pending = import_file(client, extension, raw)
    assert pending['extracted'] is False and pending['unit_count'] == pending['character_count'] == 0
    assert calls == [] and pending['latest_task'] is None
    assert client.get('/api/v1/documents').json()[0]['extracted'] is False
    assert client.get(f"/api/v1/documents/{pending['id']}/original").content == raw
    folder = app.state.document_analyses.documents.folder(pending['id'])
    assert not (folder/'content.json').exists()
    assert import_file(client, extension, raw)['id'] == pending['id']
    assert client.get(f"/api/v1/documents/{pending['id']}/content").status_code == 409
    assert client.post(f"/api/v1/documents/{pending['id']}/analyses").status_code == 409
    state = finish(client, app, pending['id'], 'rapidocr')
    assert state['status'] == 'done', state
    prepared = client.get('/api/v1/documents').json()[0]
    assert prepared['id'] == state['document_id'] and prepared['character_count'] > 0
    assert calls == ['rapidocr'] and not folder.exists()
    assert client.post(f"/api/v1/documents/{prepared['id']}/extract").status_code == 409
    assert calls == ['rapidocr']


@pytest.mark.parametrize("deferred,fmt,expected", [
    (False, "text", ["# One", "a*b"]),
    (True, "markdown", [r"\# One", r"a\*b"]),
])
def test_local_pdf_source_format_depends_on_entry(client, app, deferred, fmt, expected):
    from app.documents.material import load_material, snapshot
    from .pdf_samples import text_pdf

    raw = text_pdf(["# One", "a*b"])
    if deferred:
        pending = import_file(client, "pdf", raw)
        state = finish(client, app, pending["id"])
        assert state["status"] == "done", state
        identifier = state["document_id"]
    else:
        upload = client.post("/api/v1/documents", data={"ocr_option": "rapidocr"}, files={"file": ("direct.pdf", raw)})
        assert upload.status_code == 201, upload.text
        identifier = upload.json()["id"]

    content = client.get(f"/api/v1/documents/{identifier}/content").json()
    material = load_material(app.state.document_imports.documents.folder(identifier))
    assert content["units"] == material["units"] == [
        {"id": f"D{n}", "label": f"第 {n} 页", "locator": {"page": n}, "format": fmt, "text": text}
        for n, text in enumerate(expected, 1)
    ]
    count = sum(map(len, expected))
    assert content["document"]["character_count"] == material["character_count"] == count
    assert snapshot(material)["character_count"] == count


def test_pending_survives_reopen_and_failure_keeps_original(client, app):
    from app.config import Settings
    from app.db import Document
    from app.main import create_app
    from fastapi.testclient import TestClient
    pending = import_file(client, 'pdf', b'invalid retained until processing')
    settings = app.state.settings_service.current
    reopened = create_app(Settings(data_dir=settings.data_dir, model_dir=settings.model_dir, log_dir=settings.log_dir,
                                   llm_key='isolated-reopened'), start_worker=False)
    with TestClient(reopened) as other:
        assert other.get('/api/v1/documents').json()[0]['id'] == pending['id']
        state = finish(other, reopened, pending['id'])
        assert state['status'] == 'failed'
        path = f"/api/v1/documents/{pending['id']}"
        assert other.get(path + '/original').content == b'invalid retained until processing'
        assert other.get('/api/v1/documents').json()[0]['extracted'] is False

        imports = reopened.state.document_imports
        state_path = imports.folder(pending['id']) / 'state.json'
        failed = imports.state(pending['id'])
        failed['parser_runs']['local'] = 'different-run'
        imports.write(pending['id'], failed)
        damaged = state_path.read_bytes()
        # 无法重试的记录不影响用户主动删除自己的资料库副本。
        retry = other.post(path + '/extract', json={'parser': 'local'})
        assert retry.status_code == 409 and retry.json()['error']['reason'] == 'corrupt_import_state'
        assert state_path.read_bytes() == damaged
        assert other.get(path + '/original').content == b'invalid retained until processing'
        assert other.delete(path).json() == {"deleted": True, "warning": None}
        assert not state_path.exists() and other.get(path + '/original').status_code == 404
        with reopened.state.sessions() as session:
            assert session.get(Document, pending['id']) is None


def test_extract_only_without_model_key_keeps_selected_local_mode_on_retry(client, app, monkeypatch):
    from app.documents.mineru import MinerUClient
    imports = app.state.document_imports
    app.state.current_settings.replace(replace(app.state.settings_service.current,
                                               llm_key='', mineru_token='isolated-mineru-token'))

    def unexpected(*args, **kwargs):
        raise AssertionError('Local extraction must not call MinerU or create a note task')

    def unavailable(*args, **kwargs):
        raise OSError('simulated temporary file error')

    monkeypatch.setattr(MinerUClient, 'parse', unexpected)
    monkeypatch.setattr(imports.analyses, 'create', unexpected)
    pending = import_file(client, 'pdf')
    path = f"/api/v1/documents/{pending['id']}"
    with monkeypatch.context() as scoped:
        scoped.setattr(imports.documents, 'prepare', unavailable)
        response = client.post(path + '/extract', json={'parser': 'local', 'generate_notes': False})
        assert response.status_code == 202, response.text
        assert response.json()['parser'] == 'local' and response.json()['task_id'] is None
        imports.executor.submit(lambda: None).result(timeout=10)
    assert client.get(path + '/extraction').json()['status'] == 'failed'
    assert client.get(path + '/original').status_code == 200

    assert client.post(path + '/extract').status_code == 202
    imports.executor.submit(lambda: None).result(timeout=10)
    state = client.get(path + '/extraction').json()
    assert state['status'] == 'done' and state['task_id'] is None, state
    assert 'notes' not in state['progress']
    prepared = client.get('/api/v1/documents').json()[0]
    assert prepared['id'] == state['document_id'] and prepared['latest_task'] is None
    content = client.get(f"/api/v1/documents/{prepared['id']}/content").json()
    assert 'First page evidence' in content['units'][0]['text']


def test_rename_and_pin_survive_background_processing(client, app):
    pending = import_file(client)
    client.patch(f"/api/v1/documents/{pending['id']}", json={'filename':'课堂笔记','pinned':True})
    assert finish(client, app, pending['id'])['status'] == 'done'
    prepared = client.get('/api/v1/documents').json()[0]
    assert prepared['filename']=='课堂笔记' and prepared['pinned'] and prepared['extracted']
    assert prepared['created_at']==pending['created_at'] and prepared['format']=='txt'


def test_same_engine_reuses_material_without_changing_content(client, app):
    raw=sample('pdf')
    def process(engine):
        pending=import_file(client,'pdf',raw)
        state=finish(client,app,pending['id'],engine)
        assert state['status']=='done',state
        return state['document_id']
    first=process('rapidocr')
    folder=app.state.document_analyses.documents.folder(first)
    saved=(folder/'content.json').read_bytes()
    assert process('rapidocr')==first
    assert (folder/'content.json').read_bytes()==saved
    assert len(client.get('/api/v1/documents').json())==1


def test_duplicate_confirm_reuses_job_and_delete_is_blocked_without_holding_lock(client, app, monkeypatch):
    from app.documents import extraction
    pending=import_file(client); entered, release=Event(),Event()
    original=extraction.extract
    def blocked(*args):
        assert app.state.worker.lock.acquire(blocking=False)
        app.state.worker.lock.release()
        entered.set(); assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(extraction,'extract',blocked)
    path=f"/api/v1/documents/{pending['id']}"
    try:
        response=client.post(path+'/extract',json={'parser':'local'})
        assert response.status_code==202 and entered.wait(5)
        assert client.post(path+'/extract').json()['task_id']==response.json()['task_id']
        assert client.delete(path).status_code==409
    finally:
        release.set()
    app.state.document_imports.executor.submit(lambda:None).result(timeout=10)
    assert client.get(path+'/extraction').json()['status']=='done'
    assert len(client.get('/api/v1/documents').json())==1


@pytest.mark.parametrize('extension', ['pdf','docx','ppt','pptx','xlsx','csv','txt','md'])
def test_restart_between_material_commit_and_import_mapping(client, app, monkeypatch, extension):
    import hashlib
    from app.db import DocumentTask
    from app.documents.imports import DocumentImports
    from app.documents.tasks import DocumentAnalyses
    from app.errors import TaskInterrupted
    imports = app.state.document_imports
    documents = imports.documents
    # Restore real task creation; this regression must prove database idempotency.
    monkeypatch.setattr(imports.analyses, 'create', DocumentAnalyses.create.__get__(imports.analyses))
    raw = sample(extension)
    pending = import_file(client, extension, raw)
    prepare, extracted = documents.prepare, []
    def interrupted(*args, **kwargs):
        result = prepare(*args, **kwargs)
        extracted.append(result['id'])
        raise TaskInterrupted()
    with monkeypatch.context() as scoped:
        scoped.setattr(documents, 'prepare', interrupted)
        response = client.post(f"/api/v1/documents/{pending['id']}/extract", json={'parser':'local'})
        assert response.status_code == 202, response.text
        imports.executor.submit(lambda:None).result(timeout=10)
    state = imports.state(pending['id'])
    assert state['status'] == 'interrupted' and state['document_id'] is None
    assert len(extracted) == 1 and not documents.folder(pending['id']).exists()
    material = documents.folder(extracted[0])
    saved = (material/'content.json').read_bytes()
    assert (material/f'original.{extension}').read_bytes() == raw
    original = hashlib.sha256(raw).hexdigest()
    expected = hashlib.sha256(f'{original}:rapidocr'.encode()).hexdigest() if extension in {'pdf','docx','pptx'} else original
    from app.db import Document
    with app.state.sessions() as session:
        assert session.get(Document, extracted[0]).fingerprint == expected
        assert session.query(DocumentTask).count() == 0
    reopened = DocumentImports(documents, imports.analyses, imports.get_settings, imports.sessions, imports.diagnostics, imports.operation_lock)
    try:
        reopened.recover()
        reopened.executor.submit(lambda:None).result(timeout=10)
        final = reopened.public(pending['id'])
        assert final and final['status'] == 'done', reopened.state(pending['id'])
        assert final['document_id'] == extracted[0] and final['task_id'] == state['task_id']
        reopened.run(pending['id'])
        reopened.recover()
        reopened.executor.submit(lambda:None).result(timeout=10)
        with app.state.sessions() as session:
            tasks = session.query(DocumentTask).all()
            assert len(tasks) == 1 and tasks[0].id == state['task_id']
        assert list(app.state.worker.pending.queue).count(('document', state['task_id'], 1)) == 1
        assert (material/'content.json').read_bytes() == saved
    finally:
        reopened.close()


def test_unsupported_cloud_parser_has_actionable_error(client):
    pending = import_file(client)
    response = client.post(f"/api/v1/documents/{pending['id']}/extract", json={"parser": "mineru_agent"})
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["reason"] == "parser_unsupported" and "PDF、PPT 和 PPTX" in error["message"]


@pytest.mark.parametrize("exc,code,reason,advice", [
    (PermissionError("private text"), "document_import_failed", "permission_denied", "访问权限"),
    (OSError(errno.ENOSPC, "private text"), "document_import_failed", "disk_full", "磁盘空间不足"),
    (FileNotFoundError("private text"), "document_import_failed", "file_missing", "找不到"),
    (RuntimeError("private text"), "internal_error", "unexpected", "未知错误"),
    (ValueError("private text"), "internal_error", "unexpected", "未知错误"),
])
def test_import_does_not_rewrite_the_logged_error(client, app, monkeypatch, exc, code, reason, advice):
    pending = import_file(client)
    def fail(path):
        raise exc
    monkeypatch.setattr("app.documents.extraction.decode_text", fail)
    result = finish(client, app, pending["id"])
    error = result["error"]
    assert result["status"] == "failed" and error["stage"] == "document_extract"
    assert (error["code"], error["reason"]) == (code, reason)
    assert advice in error["message"] and "损坏" not in error["message"] and "private text" not in str(error)
    path = app.state.pipeline.get_settings().log_dir / error["log_file"].split("/")[-1]
    text = path.read_text(encoding="utf-8")
    assert f"简要说明：{error['message']}" in text and error["error_id"] in text and reason in text
    assert client.get("/api/v1/documents").json()[0]["extraction"]["error"] == error


def test_invalid_document_and_submit_failure_keep_original_codes(client, app, monkeypatch):
    from app.errors import AppError
    pending = import_file(client, "docx", b"broken office archive")
    error = finish(client, app, pending["id"])["error"]
    assert error["code"] == "invalid_document" and error["reason"] == "invalid_format"
    assert "文档无法解析" in error["message"]

    def fail(*args, **kwargs):
        raise AppError("model_not_configured", "请先填写 API 配置。")
    monkeypatch.setattr(app.state.document_imports.analyses, "create", fail)
    pending = import_file(client)
    error = finish(client, app, pending["id"])["error"]
    assert (error["code"], error["stage"]) == ("model_not_configured", "document_submit")
    assert error["message"] == "请先填写 API 配置。"


def test_changing_parser_after_extraction_reports_existing_material(client, app, monkeypatch):
    from app.errors import AppError

    def fail_submit(*args, **kwargs):
        raise AppError("model_not_configured", "请先填写 API 配置。")

    monkeypatch.setattr(app.state.document_imports.analyses, "create", fail_submit)
    pending = import_file(client, "pdf")
    state = finish(client, app, pending["id"])
    assert state["status"] == "failed" and state["document_id"]
    response = client.post(f"/api/v1/documents/{pending['id']}/extract", json={"parser": "mineru_agent"})
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "document_already_prepared" and "重新导入" in error["message"]


def test_cloud_import_keeps_http_status_but_not_signed_url_or_response(client, app, monkeypatch):
    imports = app.state.document_imports
    pending = import_file(client, "pdf")
    def fail(*args):
        request = httpx.Request("GET", "https://example.invalid/document?sig=private-signature")
        httpx.Response(503, text="private-body", request=request).raise_for_status()
    monkeypatch.setattr(imports, "cloud", fail)
    path = f"/api/v1/documents/{pending['id']}"
    assert client.post(path + "/extract", json={"parser": "mineru_agent"}).status_code == 202
    imports.executor.submit(lambda: None).result(timeout=10)
    error = client.get(path + "/extraction").json()["error"]
    assert error["code"] == "mineru_failed" and error["stage"] == "document_cloud"
    assert error["reason"] == "upstream_http" and error["upstream_status"] == 503
    text = (imports.get_settings().log_dir / error["log_file"].split("/")[-1]).read_text(encoding="utf-8")
    assert "HTTPStatusError" in text and error["message"] in text
    assert "private-signature" not in text and "private-body" not in text


@pytest.mark.parametrize("options,stage", [({}, "document_cloud"), ({"parser": "local"}, "document_extract")])
def test_truncated_pdf_is_a_format_error_before_any_cloud_submission(client, app, monkeypatch, options, stage):
    from app.documents.mineru import MinerUClient
    monkeypatch.setattr(MinerUClient, "parse", lambda *args: pytest.fail("损坏的 PDF 不得向云端提交"))
    pending = import_file(client, "pdf", b"%PDF-1.7\ntruncated")
    path = f"/api/v1/documents/{pending['id']}"
    assert client.post(path + "/extract", json=options).status_code == 202
    app.state.document_imports.executor.submit(lambda: None).result(timeout=10)
    status = client.get(path + "/extraction").json()
    error = status["error"]
    assert status["status"] == "failed" and error["code"] == "invalid_document"
    assert error["reason"] == "invalid_format" and error["stage"] == stage
    report = app.state.pipeline.get_settings().log_dir / error["log_file"].split("/")[-1]
    assert f"简要说明：{error['message']}" in report.read_text(encoding="utf-8")


def test_disk_full_after_extraction_is_a_save_error(client, app, monkeypatch):
    from pathlib import Path
    pending = import_file(client)
    write = Path.write_text
    def full(path, *args, **kwargs):
        if path.name == "content.json":
            raise OSError(errno.ENOSPC, "test-only-disk-error")
        return write(path, *args, **kwargs)
    monkeypatch.setattr(Path, "write_text", full)
    status = finish(client, app, pending["id"])
    error = status["error"]
    assert status["status"] == "failed" and error["reason"] == "disk_full"
    assert error["stage"] == "document_save" and "空间不足" in error["message"]
    assert "test-only-disk-error" not in str(status)


@pytest.mark.parametrize("extension,member", [
    ("docx", "word/document.xml"), ("pptx", "ppt/presentation.xml"), ("xlsx", "xl/workbook.xml")
])
def test_missing_office_manifest_is_a_confirmed_format_failure(client, app, extension, member):
    import io
    import zipfile
    original = io.BytesIO()
    with zipfile.ZipFile(original, "w") as archive:
        archive.writestr(member, "<document/>")
    pending = import_file(client, extension, original.getvalue())
    status = finish(client, app, pending["id"])
    assert status["status"] == "failed"
    error = status["error"]
    assert (error["code"], error["reason"]) == ("invalid_document", "invalid_format")
    assert "文档无法解析" in error["message"] and error["stage"] == "document_extract"


@pytest.mark.parametrize("broken", [b'{"status":', b'{"status":"running","parser":"mineru_agent","task_id":null}'])
def test_bad_import_blocks_retry_but_not_recovery_or_manual_delete(client, app, monkeypatch, broken):
    from fastapi.testclient import TestClient
    from app.db import DocumentTask
    from app.main import create_app

    normal = import_file(client)
    bad = import_file(client, "pdf", b"isolated original")
    imports = app.state.document_imports
    with monkeypatch.context() as patch:
        # 持久化用户确认的、只提取的入队回执；实际执行交给下一次应用启动。
        patch.setattr(imports.executor, "submit", lambda *_: None)
        accepted = client.post(f"/api/v1/documents/{normal['id']}/extract", json={"parser": "local", "generate_notes": False})
        assert accepted.status_code == 202 and accepted.json()["task_id"] is None
    folder = imports.folder(bad["id"])
    folder.mkdir()
    state_path = folder / "state.json"
    state_path.write_bytes(broken)
    reopened = create_app(imports.get_settings(), start_worker=False)
    recovered = reopened.state.document_imports
    calls, run = [], recovered.run
    def collect(source):
        calls.append(source)
        return run(source)
    monkeypatch.setattr(recovered, "run", collect)
    with TestClient(reopened) as other:
        recovered.executor.submit(lambda: None).result(timeout=10)
        assert calls == [normal["id"]]
        receipt = other.get(f"/api/v1/documents/{normal['id']}/extraction").json()
        formal = receipt["document_id"]
        assert receipt["status"] == "done" and receipt["task_id"] is None
        assert other.get(f"/api/v1/documents/{formal}/content").status_code == 200
        rows = {doc["id"]: doc["extraction"] for doc in other.get("/api/v1/documents").json()}
        assert rows == {formal: receipt, bad["id"]: None}
        path = f"/api/v1/documents/{bad['id']}"
        blocked = (other.get(path + "/extraction"), other.get(path + "/extraction"),
                   other.post(path + "/extract", json={"parser": "mineru_agent"}))
        assert all(r.status_code == 409 and r.json()["error"]["reason"] == "corrupt_import_state" for r in blocked)
        assert len({r.json()["error"]["error_id"] for r in blocked}) == 1
        assert len(list(reopened.state.diagnostics.directory.glob("*.log"))) == 1
        assert other.delete(f"/api/v1/documents/{formal}").json() == {"deleted": True, "warning": None}
        assert other.get(path + "/original").content == b"isolated original" and state_path.read_bytes() == broken
        assert other.delete(path).json() == {"deleted": True, "warning": None}
        assert not folder.exists()
        with reopened.state.sessions() as session:
            assert session.query(DocumentTask).count() == 0


def test_unreadable_import_directory_fails_request_and_cleans_failed_startup(client, app, monkeypatch):
    import os
    from fastapi.testclient import TestClient
    from app.main import create_app

    restarted = create_app(app.state.document_imports.get_settings())
    imports = restarted.state.document_imports
    failure = PermissionError("isolated import directory denied")
    def deny_root(original):
        def read(path, *args, **kwargs):
            if path == imports.root or path == str(imports.root):
                raise failure
            return original(path, *args, **kwargs)
        return read
    for name in ("listdir", "scandir"):
        monkeypatch.setattr(os, name, deny_root(getattr(os, name)))
    assert client.get("/api/v1/documents").status_code == 500
    with pytest.raises(PermissionError) as error, TestClient(restarted):
        pytest.fail("directory failure must not appear as a healthy empty library")
    assert error.value is failure
    assert not restarted.state.worker.thread.is_alive() and imports.stopping.is_set()
    assert restarted.state.downloads.closed and restarted.state.playback.closed
