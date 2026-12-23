"""Public video error contract, using synthetic worker messages only."""
import errno
import importlib
import json
from pathlib import Path

import pytest

from app.video_download import bilibili, metadata, process

download = importlib.import_module("app.video_download.download")
ROOT = "/api/v1/video-downloads"
VIDEO = "https://www.bilibili.com/video/BV1UhpK6RErH?p=2"
SECRET = "synthetic-private-worker-output"


@pytest.mark.parametrize("stage", ["bilibili_parts", "stream_metadata"])
@pytest.mark.parametrize(("worker_error", "reason", "key", "value"), [
    ({"status": 412}, "upstream_rejected", "upstream_status", 412),
    ({"provider_code": -412}, "provider_rejected", "provider_code", -412),
])
def test_upstream_http_and_platform_codes_remain_distinct_in_api_and_task(
        client, app, monkeypatch, stage, worker_error, reason, key, value):
    sessions = app.state.bilibili_sessions
    sessions.state, sessions._cookies = "logged_in", {"SESSDATA": SECRET}
    calls = []

    def failing_worker(args, timeout, **options):
        assert SECRET not in json.dumps(args)
        calls.append(Path(args[1]).name)
        return json.dumps({"error": True, **worker_error, "debug": SECRET})

    def no_download(*args, **kwargs):
        pytest.fail("未取得合格画质不应开始下载")

    if stage == "bilibili_parts":
        monkeypatch.setattr(process, "run_process", failing_worker)
        monkeypatch.setattr(metadata, "run_process", no_download)
    else:
        selected = bilibili.parts_from_info({"bvid": "BV1UhpK6RErH", "pages": [
            {"page": 1, "cid": 111, "duration": 1},
            {"page": 2, "cid": 222, "duration": 2},
        ]}, 2)
        monkeypatch.setattr(metadata, "read_parts", lambda *a, **kw: selected)
        monkeypatch.setattr(metadata, "run_process", failing_worker)
    monkeypatch.setattr(download, "run_process", no_download)

    def check(reference):
        assert reference["stage"] == stage
        assert reference["reason"] == reason and reference[key] == value
        assert ({"provider_code", "upstream_status"} - {key}).isdisjoint(reference)
        assert reference["error_id"] and SECRET not in json.dumps(reference)
        assert reference["log_saved"]
        report = app.state.diagnostics.directory / Path(reference["log_file"]).name
        assert SECRET not in report.read_text(encoding="utf8")

    preview = client.post(f"{ROOT}/parse", json={"url": VIDEO})
    assert preview.status_code == 502
    assert preview.headers["X-Request-ID"]
    check(preview.json()["error"])

    start = client.post(ROOT, json={"url": VIDEO, "quality": 360})
    assert start.status_code == 202
    app.state.video_downloads.thread.join(10)
    assert not app.state.video_downloads.thread.is_alive()
    task = client.get(f'{ROOT}/{start.json()["id"]}')
    assert task.status_code == 200 and task.json()["status"] == "failed"
    check(task.json()["error"])
    assert len(calls) == 2

@pytest.mark.parametrize(("errnum", "reason"), [(errno.ENOSPC, "disk_full"), (errno.EACCES, "write_denied")])
def test_snapshot_write_failure_reaches_public_task_without_private_path(client, app, monkeypatch, errnum, reason):
    original = Path.write_text

    def write(path, *args, **kwargs):
        if path.name == "source.info.json":
            raise OSError(errnum, SECRET, str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write)
    info = {"id": "fixture", "formats": [{"height": 360, "vcodec": "h264"}]}
    monkeypatch.setattr(metadata, "run_process", lambda *a, **kw: json.dumps(info))
    start = client.post(ROOT, json={"url": "https://www.youtube.com/watch?v=BaW_jenozKc", "quality": 360})
    assert start.status_code == 202
    app.state.video_downloads.thread.join(10)
    item = client.get(f'{ROOT}/{start.json()["id"]}').json()
    assert item["status"] == "failed"
    error = item["error"]
    assert error["stage"] == "stream_metadata" and error["reason"] == reason
    assert SECRET not in json.dumps(error)
    report = app.state.diagnostics.directory / Path(error["log_file"]).name
    assert SECRET not in report.read_text(encoding="utf-8")


def _valid_worker_parts():
    return bilibili.parts_from_info({"bvid": "BV1UhpK6RErH", "pages": [
        {"page": 1, "cid": 111, "duration": 1},
        {"page": 2, "cid": 222, "duration": 2},
    ]}, 2)


@pytest.mark.parametrize("damage", [
    "empty", "source_cid_missing", "source_cid_mismatch", "source_page_mismatch",
    "selected_missing", "selected_out_of_range", "invalid_duration",
])
def test_invalid_parts_success_envelope_is_worker_protocol_error(client, monkeypatch, damage):
    data = _valid_worker_parts()
    if damage == "empty":
        data = {"parts": [], "source": {}}
    elif damage == "source_cid_missing":
        del data["source"]["cid"]
    elif damage == "source_cid_mismatch":
        data["source"]["cid"] = 111
    elif damage == "source_page_mismatch":
        data["source"]["page"] = 1
    elif damage == "selected_missing":
        del data["selected_part"]
    elif damage == "selected_out_of_range":
        data["selected_part"] = 3
    elif damage == "invalid_duration":
        data["parts"][1]["duration"] = False
    monkeypatch.setattr(process, "run_process", lambda *a, **kw: json.dumps(data))
    monkeypatch.setattr(metadata, "run_process", lambda *a, **kw: pytest.fail("无效分 P 协议不得继续抽流"))
    response = client.post(f"{ROOT}/parse", json={"url": VIDEO})
    assert response.status_code == 500
    assert response.json()["error"]["stage"] == "bilibili_parts"
    assert response.json()["error"]["reason"] == "worker_protocol_invalid"


@pytest.mark.parametrize(("message", "reason"), [
    (bilibili.PART_INVALID, "invalid_part"), (bilibili.PART_NOT_FOUND, "part_not_found"),
])
def test_part_format_and_out_of_range_remain_distinct(client, monkeypatch, message, reason):
    monkeypatch.setattr(process, "run_process", lambda *a, **kw: json.dumps({"error": message}))
    monkeypatch.setattr(metadata, "run_process", lambda *a, **kw: pytest.fail("无效分 P 不得继续抽流"))
    response = client.post(f"{ROOT}/parse", json={"url": VIDEO})
    assert response.status_code == 400
    assert response.json()["error"]["reason"] == reason
