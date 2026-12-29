import asyncio
import json
import threading
from dataclasses import replace
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.analysis.budgets import message_characters
from app.analysis.checkpoints import MIND_MAP_CLEANUP, mind_map_path
from app.analysis.mind_map import MindMap, MindMapModel, note_payload
from app.db import Document, DocumentTask, Task, Video
from app.documents.notes import retain_two
from app.main import create_app
from app.note_mind_maps import MindMaps
from app.settings.model_profiles import ProfileInput, edit, find, for_profile
from app.videos.notes import retain_two_notes


def test_map_path_rechecks_transient_mismatch_and_rejects_redirection(tmp_path, monkeypatch):
    expected = tmp_path / "mind-maps" / "first.tree.json"
    redirected = tmp_path / "outside" / "first.json"
    results = iter([Path("\\\\?\\" + str(expected)), expected, redirected, redirected])
    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", lambda self: next(results))
        assert mind_map_path(tmp_path, "first") == expected
        with pytest.raises(ValueError, match="invalid_mind_map_path"):
            mind_map_path(tmp_path, "first")


def store_note(app, kind, task_id, day, *, long=False, complete=True):
    parent, task, field = (Video, Task, "video_id") if kind == "video" else (Document, DocumentTask, "document_id")
    fields = {"duration": 30, "video_codec": "h264"} if kind == "video" else {"format": "txt", "unit_count": 1, "character_count": 10}
    date = f"2026-11-{day:02}"
    result = {"format_version": 4, "complete": complete, "title": f"笔记 {task_id}", "overview_paragraphs": ["概览"],
              "chapters": [{"title": "第一章", "markdown": "首章正文。" * (1000 if long else 1)},
                           {"title": "短章", "markdown": "短章正文。"},
                           {"title": "末章", "markdown": "末章正文。" * (1000 if long else 1)}]}
    with app.state.sessions.begin() as session:
        if session.get(parent, "source") is None:
            session.add(parent(id="source", fingerprint="source", filename="示例", size_bytes=10, **fields))
            session.flush()
        session.add(task(id=task_id, status="succeeded", config={}, result=result, updated_at=date,
                         **{field: "source"}, **({"completed_at": date} if kind == "document" else {})))
    folder = app.state.current_settings.read().data_dir / f"{kind}s" / "source"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "mind-maps" / f"{task_id}.tree.json"


def sample_tree(topic="关系图"):
    return {"topic": topic, "branches": [{"title": "核心概念", "children": [
        {"title": "平衡关系", "sections": [1, 2, 3], "children": [
            {"title": "适用条件", "children": [{"title": "温度不变", "children": []}]},
            {"title": r"\(K^{⦵}=p(CO_{2})/p^{⦵}\)", "children": []}]}]}]}


@pytest.fixture
def model_api(app, monkeypatch):
    current = app.state.current_settings
    profile = ProfileInput(name="导图测试配置", model="test/mind-map", base_url="https://mind-map.invalid/v1",
                           token="isolated-map-token", stream=False)
    saved = edit(replace(current.read(), llm_input_text_limit=2400), profile)
    current.replace(saved)
    fake = SimpleNamespace(profile_id=saved.llm_profiles[-1]["id"], calls=[], answers=[], release=threading.Event(),
                           invalid=False, topic="关系图", finish_reason="stop")
    fake.release.set()

    async def response(_, request):
        fake.calls.append((request, json.loads(request.content)))
        while not fake.release.is_set():
            await asyncio.sleep(0.01)
        tree = sample_tree(fake.topic)
        if fake.answers:
            content = fake.answers.pop(0)
        else:
            content = "{}" if fake.invalid else json.dumps(tree, ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": fake.finish_reason}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", response)
    return fake


def start(client, endpoint, model_api, replace=False):
    response = client.post(endpoint, json={"llm_profile_id": model_api.profile_id, "replace_existing": replace})
    assert response.status_code == 202, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def wait_state(client, endpoint, status):
    deadline = monotonic() + 8
    while True:
        response = client.get(endpoint)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        state = response.json()
        if state["status"] == status:
            return state
        assert monotonic() < deadline, state
        sleep(0.03)


@pytest.mark.parametrize("invalid", [r"\(\ce{SO4^2-}\)", r"\(_{2}O\)", r"\(Ca^{2}^{+}\)",
                                     r"\ce{SO4^2-}", "$SO_{4}^{2-}$", "$$SO_{4}^{2-}$$",
                                     r"\(SO_{4}^{2-}", r"SO_{4}^{2-}\)", r"\[SO_{4}^{2-}\]"])
def test_unsupported_formula_markup_is_rejected(invalid):
    value = sample_tree("硫酸根")
    concept = value["branches"][0]["children"][0]
    concept["children"] = [{"title": t, "children": []} for t in (r"\(SO_{4}^{2−}\)", "SO₄²⁻", "file_name 价格 $5 到 $10")]
    assert MindMap.model_validate(value).model_dump() == value
    concept["children"][0]["title"] = invalid
    with pytest.raises(ValidationError, match="公式"):
        MindMap.model_validate(value)


def test_formula_scripts_count_toward_visible_label_limit():
    value = sample_tree("字" * 57 + r"\(CO_{2}\)")
    assert MindMap.model_validate(value).model_dump() == value
    value["topic"] = "字" + value["topic"]
    with pytest.raises(ValidationError, match="60"):
        MindMap.model_validate(value)


def test_map_limits_depth_size_and_combined_sentences():
    tree = sample_tree()
    concept = tree["branches"][0]["children"][0]
    point = concept["children"][0]
    for title in ["栈是后进先出；队列是先进先出", "字" * 33]:
        point["title"] = title
        with pytest.raises(ValidationError, match="一个要点"):
            MindMap.model_validate(tree)
    point["title"] = "条件"
    point["children"][0]["children"] = [{"title": "多余层级"}]
    with pytest.raises(ValidationError, match="一层细节"):
        MindMap.model_validate(tree)
    point["children"][0]["children"] = []
    tree["branches"][0]["children"] *= 16
    tree["branches"] *= 4
    with pytest.raises(ValidationError, match="240"):
        MindMap.model_validate(tree)


@pytest.mark.parametrize("status,reason,attempts,detail", [
    (429, "insufficient_quota", 1, "insufficient balance"),
    (429, "rate_limited", 3, "too many requests"),
    (503, "upstream_5xx", 3, "service unavailable"),
    (401, "authentication_failed", 1, "invalid key: isolated-map-token"),
])
def test_map_http_failure_keeps_cause_in_status_and_each_report(
        app, client, model_api, monkeypatch, status, reason, attempts, detail):
    store_note(app, "video", "first", 1)
    endpoint = "/api/v1/note-mind-maps/video/first"

    async def reject(_, request):
        model_api.calls.append(request)
        return httpx.Response(status, json={"error": {"message": detail}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject)
    start(client, endpoint, model_api)
    error = wait_state(client, endpoint, "failed")["error"]
    assert len(model_api.calls) == attempts
    assert error["upstream_status"] == status and error["reason"] == reason
    expected = detail.replace("isolated-map-token", "[REDACTED]")
    assert error["message"] == f"HTTP {status} · {expected}"
    reports = list(app.state.current_settings.read().log_dir.glob("*.log"))
    assert len(reports) == attempts
    for report in reports:
        text = report.read_text(encoding="utf-8")
        assert f'"upstream_status": {status}' in text and reason in text
        assert expected in text and "isolated-map-token" not in text


def test_map_keeps_short_conclusions_and_merges_sources_without_extra_levels(app, client, model_api):
    store_note(app, "video", "first", 1)
    endpoint = "/api/v1/note-mind-maps/video/first"
    model_api.answers.append(json.dumps({"topic": "练习", "branches": [
        {"title": "怎样坚持", "children": [
            {"title": "先从五分钟开始", "sections": [1, 3]},
            {"title": "中断后怎么回来", "sections": [2], "children": [{"title": "从上次停下处继续"}]},
        ]},
    ]}, ensure_ascii=False))
    start(client, endpoint, model_api)
    assert wait_state(client, endpoint, "idle")["map_revision"]
    assert len(model_api.calls) == 1
    short, expanded = client.get(endpoint + "/tree").json()["branches"][0]["children"]
    assert short == {"title": "先从五分钟开始", "sections": [1, 3], "children": []}
    assert expanded["children"] == [{"title": "从上次停下处继续", "children": []}]


def test_incomplete_chapter_coverage_repairs_once_and_never_overwrites(app, client, model_api):
    path = store_note(app, "video", "first", 1)
    endpoint = "/api/v1/note-mind-maps/video/first"
    incomplete = sample_tree()
    incomplete["branches"][0]["children"][0]["sections"] = [1, 3, 4]
    invalid = json.dumps(incomplete, ensure_ascii=False)
    model_api.answers.append(invalid)
    start(client, endpoint, model_api)
    assert wait_state(client, endpoint, "idle")["map_revision"]
    assert len(model_api.calls) == 2
    messages = model_api.calls[1][1]["messages"]
    assert any("缺失章节 [2]" in m["content"] and "无效章节编号 [4]" in m["content"] for m in messages)
    previous = path.read_bytes()
    model_api.answers.extend([invalid, invalid])
    start(client, endpoint, model_api, replace=True)
    assert wait_state(client, endpoint, "failed")["error"]["code"] == "invalid_model_output"
    assert len(model_api.calls) == 4 and path.read_bytes() == previous


@pytest.mark.parametrize("kind", ["video", "document"])
def test_previous_flat_tree_requires_manual_regeneration_and_is_preserved(app, client, model_api, kind):
    path = store_note(app, kind, "first", 1)
    path.parent.mkdir()
    legacy = path.with_name("first.json")
    legacy.write_bytes(b'{"topic":"old","branches":[{"title":"a","points":["b"]}]}')
    original = legacy.read_bytes()
    endpoint = f"/api/v1/note-mind-maps/{kind}/first"
    assert client.get(endpoint).json() == {"status": "outdated", "map_revision": None, "error": None}
    assert client.get(endpoint + "/tree").status_code == 404 and not model_api.calls
    start(client, endpoint, model_api, replace=True)
    assert wait_state(client, endpoint, "idle")["map_revision"]
    assert client.get(endpoint + "/tree").json() == sample_tree()
    assert path.is_file() and legacy.read_bytes() == original


def test_truncated_map_reports_limit_and_retries_with_saved_budget(app, client, model_api):
    path = store_note(app, "video", "first", 1)
    endpoint = "/api/v1/note-mind-maps/video/first"
    model_api.finish_reason = "length"
    start(client, endpoint, model_api)
    error = wait_state(client, endpoint, "failed")["error"]
    assert error["code"] == "model_output_truncated" and not path.exists()
    assert "32768" in error["message"] and "思维导图输出上限" in error["message"]
    assert client.put("/api/v1/settings/note-style", json={
        "summary_prompt": "", "output_tokens": {"mind_map": 48000}}).status_code == 200
    model_api.finish_reason = "stop"
    start(client, endpoint, model_api)
    assert wait_state(client, endpoint, "idle")["map_revision"]
    assert [body["max_tokens"] for _, body in model_api.calls] == [32768, 48000]


def test_raw_chemical_formula_triggers_repair_before_saving(app, client, model_api):
    store_note(app, "video", "first", 1)
    assert client.put("/api/v1/settings/note-style", json={
        "summary_prompt": "", "output_tokens": {"mind_map": 12000}}).status_code == 200
    endpoint = "/api/v1/note-mind-maps/video/first"
    tree = sample_tree("化学")
    tree["branches"][0]["children"][0]["children"][0]["title"] = r"\ce{SO4^2-}"
    invalid = json.dumps(tree, ensure_ascii=False)
    model_api.answers.append(invalid)
    start(client, endpoint, model_api)
    assert wait_state(client, endpoint, "idle")["map_revision"]
    assert [body["max_tokens"] for _, body in model_api.calls] == [12000, 12000]
    assert model_api.calls[1][1]["messages"][-2] == {"role": "assistant", "content": invalid}
    assert client.get(endpoint + "/tree").json()["topic"] == model_api.topic


def test_repair_fits_when_complete_note_uses_exact_input_budget(app, client, model_api):
    store_note(app, "video", "first", 1)
    endpoint = "/api/v1/note-mind-maps/video/first"
    current = app.state.current_settings.read()
    model = MindMapModel(for_profile(current, find(current, model_api.profile_id)))
    limit = model.settings.llm_input_text_limit
    with app.state.sessions.begin() as session:
        task = session.get(Task, "first")
        original = {**task.result, "content_type": "操作教程"}
        remaining = limit - model.input_characters("mind_map", note_payload(model, original))
        first, *other = original["chapters"]
        task.result = {**original, "chapters": [{**first, "markdown": first["markdown"] + "字" * remaining}, *other]}
    model_api.answers.append('{"topic":"缺少分支"}')
    start(client, endpoint, model_api)
    state = wait_state(client, endpoint, "idle")
    assert state["map_revision"]
    first_request, repair = [body["messages"] for _, body in model_api.calls]
    assert message_characters(first_request) == limit
    assert message_characters(repair) <= limit
    assert [message["role"] for message in repair] == ["system", "user"]
    # 原始 Schema 已含 branches，单独看本次修正是否指出缺少的字段。
    assert "branches" in repair[0]["content"].replace(first_request[0]["content"], "")
    whole, compressed = (json.loads(messages[1]["content"]) for messages in (first_request, repair))
    assert whole["content_type"] == compressed["content_type"] == "操作教程"
    assert (compressed["title"], compressed["overview"]) == (whole["title"], whole["overview"])
    assert [chapter["title"] for chapter in compressed["sections"]] == ["第一章", "短章", "末章"]
    assert [chapter["text"][:4] for chapter in compressed["sections"]] == ["首章正文", "短章正文", "末章正文"]
    assert len(compressed["sections"][0]["text"]) < len(whole["sections"][0]["text"])


@pytest.mark.parametrize("kind", ["video", "document"])
def test_selected_api_long_notes_tree_and_version_identity(app, client, model_api, kind):
    path = store_note(app, kind, "first", 1, long=True)
    legacy = path.with_name("first.png")
    legacy.parent.mkdir()
    legacy.write_bytes(b"old PNG is not a tree")
    store_note(app, kind, "second", 2)
    endpoint = f"/api/v1/note-mind-maps/{kind}/first"
    other = f"/api/v1/note-mind-maps/{kind}/second"
    assert client.get(endpoint).json() == {"status": "idle", "map_revision": None, "error": None}
    assert client.get(endpoint + "/tree").status_code == 404

    model_api.release.clear()
    assert start(client, endpoint, model_api)["status"] == "generating"
    assert start(client, endpoint, model_api, replace=True)["status"] == "generating"
    assert client.get(other).json()["map_revision"] is None
    model_api.release.set()
    ready = wait_state(client, endpoint, "idle")
    assert ready["map_revision"]
    assert len(model_api.calls) == 1
    request, body = model_api.calls[0]
    assert str(request.url) == "https://mind-map.invalid/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer isolated-map-token"
    assert body["model"] == "test/mind-map"
    assert body["max_tokens"] == 32768
    assert message_characters(body["messages"]) <= 2400
    note = json.loads(body["messages"][-1]["content"])
    assert note["title"] == "笔记 first" and note["overview"] == ["概览"]
    assert [chapter["title"] for chapter in note["sections"]] == ["第一章", "短章", "末章"]
    assert [chapter["id"] for chapter in note["sections"]] == [1, 2, 3]
    assert [chapter["text"][:4] for chapter in note["sections"]] == ["首章正文", "短章正文", "末章正文"]
    assert note["sections"][1]["text"] == "短章正文。"

    tree = client.get(endpoint + "/tree")
    assert tree.headers["content-type"] == "application/json"
    assert tree.headers["cache-control"] == "no-store"
    assert tree.json() == sample_tree(model_api.topic)
    assert tree.json() == json.loads(path.read_text(encoding="utf-8"))
    assert not path.with_suffix(".tmp").exists()
    assert legacy.read_bytes() == b"old PNG is not a tree"
    assert client.get(endpoint + "/image").status_code == 404
    assert start(client, endpoint, model_api) == ready
    assert len(model_api.calls) == 1
    with TestClient(create_app(app.state.current_settings.read(), start_worker=False)) as reopened:
        assert reopened.get(endpoint).json() == ready
        assert reopened.get(endpoint + "/tree").json() == tree.json()


@pytest.mark.parametrize("kind", ["video", "document"])
def test_regeneration_repair_failure_keeps_tree_and_retry_replaces(app, client, model_api, kind):
    path = store_note(app, kind, "first", 1)
    endpoint = f"/api/v1/note-mind-maps/{kind}/first"
    start(client, endpoint, model_api)
    original = wait_state(client, endpoint, "idle")
    tree = path.read_bytes()
    assert json.loads(model_api.calls[0][1]["messages"][-1]["content"])["sections"][-1]["text"] == "末章正文。"

    model_api.invalid = True
    assert start(client, endpoint, model_api, replace=True)["map_revision"] == original["map_revision"]
    failure = wait_state(client, endpoint, "failed")
    assert failure["error"]["code"] == "invalid_model_output"
    assert failure["map_revision"] == original["map_revision"]
    assert client.get(endpoint + "/tree").json() == json.loads(tree)
    assert len(model_api.calls) == 3
    model_api.invalid = False
    model_api.topic = "更新的思维导图"
    assert client.put("/api/v1/settings/note-style", json={
        "summary_prompt": "", "output_tokens": {"mind_map": 16384}}).status_code == 200
    start(client, endpoint, model_api, replace=True)
    assert wait_state(client, endpoint, "idle")["map_revision"] != original["map_revision"]
    assert model_api.calls[-1][1]["max_tokens"] == 16384
    assert path.read_bytes() != tree


@pytest.mark.parametrize("kind", ["video", "document"])
@pytest.mark.parametrize("operation", ["write_text", "replace"])
def test_atomic_save_failure_keeps_tree_and_removes_temporary(app, client, model_api, monkeypatch, kind, operation):
    path = store_note(app, kind, "first", 1)
    endpoint = f"/api/v1/note-mind-maps/{kind}/first"
    start(client, endpoint, model_api)
    ready = wait_state(client, endpoint, "idle")
    original = path.read_bytes()
    temporary = path.with_suffix(".tmp")
    method = getattr(Path, operation)

    def fail(source, *args, **kwargs):
        if source == temporary:
            if operation == "write_text":
                source.write_bytes(b"partial JSON")
            raise OSError("simulated mind-map save failure")
        return method(source, *args, **kwargs)

    model_api.topic = "替换的新树"
    with monkeypatch.context() as patch:
        patch.setattr(Path, operation, fail)
        start(client, endpoint, model_api, replace=True)
        failure = wait_state(client, endpoint, "failed")
    assert failure["error"]["code"] == "mind_map_generation_failed"
    assert failure["map_revision"] == ready["map_revision"]
    assert path.read_bytes() == original
    assert client.get(endpoint + "/tree").json() == json.loads(original)
    assert not temporary.exists()


@pytest.mark.parametrize("kind", ["video", "document"])
def test_retirement_cleans_files_and_prevents_late_publication(app, client, model_api, monkeypatch, kind):
    path = store_note(app, kind, "first", 1)
    endpoint = f"/api/v1/note-mind-maps/{kind}/first"
    start(client, endpoint, model_api)
    wait_state(client, endpoint, "idle")
    assert path.exists()
    legacy = path.with_name("first.png")
    legacy.write_bytes(b"old PNG")

    model_api.release.clear()
    saved = threading.Event()
    original = MindMaps.save

    def watch_save(self, *args):
        try:
            return original(self, *args)
        finally:
            saved.set()

    monkeypatch.setattr(MindMaps, "save", watch_save)
    start(client, endpoint, model_api, replace=True)
    kept = store_note(app, kind, "second", 1)
    store_note(app, kind, "third", 1)
    store_note(app, kind, "partial", 4, complete=False)
    retain = retain_two_notes if kind == "video" else retain_two
    task_table = Task if kind == "video" else DocumentTask
    pipeline = app.state.pipeline if kind == "video" else app.state.document_pipeline
    with app.state.sessions.begin() as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if kind == "document":
            session.get(task_table, "first").updated_at = "2026-11-05"
        pipeline.checkpoint_cleanup.defer_mind_maps(retain(session, "source"))
    versions = client.get(f"/api/v1/{kind}s/source/analyses").json()
    assert [task["id"] for task in versions] == ["third", "second"]
    assert client.get(endpoint).status_code == 409
    assert client.get(endpoint + "/tree").status_code == 409
    with app.state.sessions() as session:
        assert session.get(task_table, "first").config[MIND_MAP_CLEANUP]
    pipeline.retry_checkpoint_cleanup()
    assert not path.exists()
    assert legacy.read_bytes() == b"old PNG"
    model_api.release.set()
    assert saved.wait(8)
    assert not path.exists()
    with app.state.sessions() as session:
        assert MIND_MAP_CLEANUP not in session.get(task_table, "first").config

    second = f"/api/v1/note-mind-maps/{kind}/second"
    start(client, second, model_api)
    wait_state(client, second, "idle")
    assert kept.exists()
    assert client.delete(f"/api/v1/{kind}s/source").status_code == 200
    assert not kept.exists()


@pytest.mark.parametrize("kind", ["video", "document"])
@pytest.mark.parametrize("suffix", [".json", ".tmp", ".png"])
def test_cleanup_retry_survives_restart_and_ignores_old_png(app, client, monkeypatch, kind, suffix):
    tree = store_note(app, kind, "first", 1)
    path = tree.with_name("first.png") if suffix == ".png" else tree.with_suffix(suffix)
    path.parent.mkdir()
    path.write_bytes(b"owned tree or old PNG")
    store_note(app, kind, "second", 2)
    store_note(app, kind, "third", 3)
    retain = retain_two_notes if kind == "video" else retain_two
    task_table = Task if kind == "video" else DocumentTask
    pipeline = app.state.pipeline if kind == "video" else app.state.document_pipeline
    with app.state.sessions.begin() as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        pipeline.checkpoint_cleanup.defer_mind_maps(retain(session, "source"))
        task = session.get(task_table, "first")
        completed_at = task.updated_at
        assert bool(task.config.get(MIND_MAP_CLEANUP)) == (suffix != ".png")

    unlink = Path.unlink

    def locked(source, *args, **kwargs):
        if source == path:
            raise PermissionError("simulated locked mind-map")
        return unlink(source, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", locked)
        pipeline.retry_checkpoint_cleanup()
    assert path.exists()
    with app.state.sessions() as session:
        assert bool(session.get(task_table, "first").config.get(MIND_MAP_CLEANUP)) == (suffix != ".png")
    with TestClient(create_app(app.state.current_settings.read())) as reopened:
        deadline = monotonic() + 8
        while True:
            with reopened.app.state.sessions() as session:
                task = session.get(task_table, "first")
                assert task.updated_at == completed_at
                pending = task.config.get(MIND_MAP_CLEANUP)
            if not pending:
                break
            assert monotonic() < deadline
            sleep(0.03)
        assert path.exists() == (suffix == ".png")
        assert reopened.get(f"/api/v1/note-mind-maps/{kind}/first/tree").status_code == 409


def test_incomplete_and_unconfigured_notes_do_not_call_model(app, client, model_api):
    store_note(app, "video", "partial", 1, complete=False)
    store_note(app, "video", "complete", 2)
    root = "/api/v1/note-mind-maps/video"
    assert client.post(root + "/partial", json={"llm_profile_id": model_api.profile_id}).status_code == 409
    assert client.get(root + "/partial/tree").status_code == 409
    assert client.post(root + "/complete", json={"llm_profile_id": "default"}).json()["error"]["code"] == "model_not_configured"
    assert client.get(root + "/missing").status_code == 404
    assert client.get(root + "/missing/tree").status_code == 404
    assert model_api.calls == []


def test_shutdown_cancels_pending_replacement_and_saved_tree_can_be_regenerated(app, model_api):
    path = store_note(app, "video", "first", 1)
    endpoint = "/api/v1/note-mind-maps/video/first"
    with TestClient(app) as client:
        start(client, endpoint, model_api)
        ready = wait_state(client, endpoint, "idle")
        tree = path.read_bytes()
        model_api.release.clear()
        start(client, endpoint, model_api, replace=True)
        assert wait_state(client, endpoint, "generating")["map_revision"] == ready["map_revision"]
    with TestClient(create_app(app.state.current_settings.read(), start_worker=False)) as reopened:
        assert reopened.get(endpoint).json() == ready
        assert reopened.get(endpoint + "/tree").json() == json.loads(tree)
        model_api.release.set()
        model_api.topic = "重启后重新生成的图"
        start(reopened, endpoint, model_api, replace=True)
        assert wait_state(reopened, endpoint, "idle")["map_revision"] != ready["map_revision"]
