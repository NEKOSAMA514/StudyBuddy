"""Public errors for local media, analysis, download storage and document extraction."""
import errno
import json
import subprocess
from pathlib import Path

import pytest

from app.db import Video
from app.errors import AppError
from app.videos.pipeline import Pipeline
from .conftest import upload
from .fakes import FakeModel, FakeRecognizer


DOWNLOADS = "/api/v1/video-downloads"
URL = "https://www.youtube.com/watch?v=BaW_jenozKc"


@pytest.mark.parametrize("failure", [RuntimeError("test failure"), AppError("model_not_downloaded", "请下载语音模型。")])
def test_asr_failure_does_not_claim_disabled_ocr_will_continue(client, app, video_file, monkeypatch, failure):
    video = upload(client, video_file)
    with app.state.sessions.begin() as session:
        session.get(Video, video["id"]).audio_codec = "aac"
    task_id = client.post(f'/api/v1/videos/{video["id"]}/analyses',
                          json={"ocr_enabled": False}).json()["task_id"]
    monkeypatch.setattr("app.videos.pipeline.extract_audio", lambda src, out, *a, **kw: out.write_bytes(b"audio"))
    recognizer = FakeRecognizer(None)

    def fail(path):
        raise failure

    monkeypatch.setattr(recognizer, "transcribe", fail)
    Pipeline(app.state.pipeline.get_settings, app.state.sessions, app.state.diagnostics,
             lambda _: recognizer, FakeModel).run(task_id)
    task = client.get(f"/api/v1/tasks/{task_id}").json()
    error = task["error"]
    assert task["status"] == "failed" and recognizer.ocr_calls == 0
    assert (error["code"], error["stage"]) == ("asr_failed", "transcribing")
    assert "开启画面文字识别" in error["message"] and "继续使用画面文字" not in error["message"]
    if isinstance(failure, AppError):
        assert failure.message in error["message"]


@pytest.mark.parametrize(("tool", "failure", "status", "code", "reason", "advice"), [
    ("ffprobe", FileNotFoundError(), 500, "tool_missing", "tool_missing", "PATH"),
    ("ffmpeg", FileNotFoundError(), 500, "tool_missing", "tool_missing", "PATH"),
    ("ffprobe", subprocess.TimeoutExpired("ffprobe", 30), 400, "media_timeout", "process_timeout", "更短"),
])
def test_local_media_tool_errors_keep_their_remedy(client, video_file, monkeypatch, tool, failure,
                                                   status, code, reason, advice):
    original = subprocess.Popen

    def popen(args, **kwargs):
        if args[0] == tool:
            raise failure
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    response = client.post("/api/v1/videos", files={"file": ("clip.mp4", video_file.read_bytes(), "video/mp4")})
    error = response.json()["error"]
    assert response.status_code == status and error["code"] == code
    assert (error["stage"], error["reason"]) == (tool, reason)
    assert advice in error["message"]
    if code == "tool_missing":
        assert tool in error["message"].lower()


def test_corrupt_uploaded_video_reports_decode_failure(client):
    response = client.post("/api/v1/videos", files={"file": ("broken.mp4", b"not video", "video/mp4")})
    error = response.json()["error"]
    assert response.status_code == 400 and error["code"] == "invalid_media"
    assert error["stage"] == "ffprobe" and error["reason"] == "media_process_failed"
    assert "解码" in error["message"]


@pytest.mark.parametrize(("flags", "status", "reason"), [
    ([True], 502, "drm_protected"), ([True, "maybe"], 400, "no_formats"),
    ([], 400, "no_formats"), ([True, False], 200, None),
])
def test_format_restriction_requires_affirmative_evidence(client, monkeypatch, flags, status, reason):
    formats = [{"format_id": f"f{n}", "height": 720, "vcodec": "h264", "acodec": "aac",
                "ext": "mp4", "url": "https://example.invalid/sample.mp4", "has_drm": value}
               for n, value in enumerate(flags)]
    formats.append({"format_id": "audio", "acodec": "aac", "vcodec": "none", "ext": "m4a",
                    "url": "https://example.invalid/audio.m4a"})
    monkeypatch.setattr("app.video_download.metadata.run_process", lambda *args, **kwargs: json.dumps({
        "id": "sample", "title": "Sample", "extractor": "test", "extractor_key": "Test",
        "webpage_url": URL, "formats": formats}))
    response = client.post(DOWNLOADS + "/parse", json={"url": URL})
    assert response.status_code == status
    if reason:
        error = response.json()["error"]
        assert error["reason"] == reason
        if reason == "drm_protected":
            assert "原平台" in error["message"] and "登录" not in error["message"]
    else:
        assert response.json()["qualities"] == [720]


@pytest.mark.parametrize(("errno_value", "reason"), [
    (errno.EACCES, "write_denied"), (errno.ENOSPC, "disk_full"), (errno.EIO, "file_io"),
])
def test_download_finalize_io_has_its_own_stage(client, app, monkeypatch, errno_value, reason):
    manager = app.state.video_downloads
    monkeypatch.setattr(manager, "_parse", lambda *a, **kw: {"url": URL, "quality_options": []})

    def downloaded(url, quality, directory, progress, *a, **kw):
        output = directory / "sample.mp4"
        output.write_bytes(b"sample")
        progress({"stage": "checking"})
        return output

    original = Path.rename

    def rename(path, target):
        if path.parent == manager.directory and path.is_dir():
            raise OSError(errno_value, "private fixture path")
        return original(path, target)

    monkeypatch.setattr("app.video_download.tasks.download_video", downloaded)
    monkeypatch.setattr(Path, "rename", rename)
    started = client.post(DOWNLOADS, json={"url": URL, "quality": 720})
    assert started.status_code == 202
    manager.thread.join(10)
    task = client.get(f'{DOWNLOADS}/{started.json()["id"]}').json()
    assert task["status"] == "failed" and task["path"] is None
    error = task["error"]
    assert (error["code"], error["stage"], error["reason"]) == ("video_download_failed", "finalize", reason)
    assert ("空间" if reason == "disk_full" else "目录") in error["message"]
    assert "private fixture path" not in str(error)


@pytest.mark.parametrize("failure_point", ["mkdir", "state"])
def test_start_storage_failure_does_not_publish_running_task(client, app, monkeypatch, failure_point):
    from app.video_download import tasks

    manager = app.state.video_downloads
    original = Path.mkdir if failure_point == "mkdir" else tasks.atomic_json

    def fail(path, *args, **kwargs):
        if path.parent == manager.directory or (path.name == "task.json" and path.parent.parent == manager.directory):
            if failure_point == "state":
                path.with_suffix(".tmp").write_bytes(b"partial")
            raise PermissionError(errno.EACCES, "private fixture path")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path if failure_point == "mkdir" else tasks,
                        "mkdir" if failure_point == "mkdir" else "atomic_json", fail)
    response = client.post(DOWNLOADS, json={"url": URL, "quality": 720})
    assert response.status_code == 500
    error = response.json()["error"]
    assert (error["code"], error["stage"], error["reason"]) == ("video_download_failed", "task_state", "write_denied")
    assert manager.current is None and not manager.locations and manager.thread is None
    assert not list(manager.directory.iterdir())
    assert "private fixture path" not in str(error)


def test_background_state_write_failure_stays_queryable(client, app, monkeypatch):
    manager = app.state.video_downloads
    monkeypatch.setattr(manager, "_parse", lambda *a, **kw: {"url": URL, "quality_options": []})

    def fail(value):
        raise OSError(errno.ENOSPC, "private write failure")

    monkeypatch.setattr(manager, "_save", fail)
    started = client.post(DOWNLOADS, json={"url": URL, "quality": 720})
    assert started.status_code == 202
    manager.thread.join(10)
    task = client.get(f'{DOWNLOADS}/{started.json()["id"]}').json()
    assert task["status"] == "failed" and task["path"] is None
    error = task["error"]
    assert (error["stage"], error["reason"]) == ("task_state", "disk_full")
    report = app.state.diagnostics.directory / Path(error["log_file"]).name
    assert "private write failure" not in str(error) + report.read_text(encoding="utf-8")

@pytest.mark.parametrize("kind", ["document", "video"])
def test_delete_cleanup_warning_preserves_committed_outcome(kind, app, client, video_file, monkeypatch):
    item = (client.post("/api/v1/documents", files={"file": ("cleanup.txt", b"isolated")}).json()
            if kind == "document" else upload(client, video_file))
    base = "/api/v1/documents" if kind == "document" else "/api/v1/videos"
    def fail(*args, **kwargs):
        raise PermissionError("isolated cleanup failure")
    with monkeypatch.context() as patch:
        patch.setattr("shutil.rmtree", fail)
        response = client.delete(f'{base}/{item["id"]}')
    receipt = response.json()
    assert response.status_code == 200 and receipt["deleted"] is True
    assert "记录已删除" in receipt["warning"]["message"] and receipt["warning"]["error_id"]
    assert not any(row["id"] == item["id"] for row in client.get(base).json())
