import importlib
import json
from pathlib import Path
import shutil

import pytest

from app.errors import AppError
from app.video_download import bilibili, metadata

download = importlib.import_module("app.video_download.download")

DOWNLOADS = "/api/v1/video-downloads"
SESSION = "/api/v1/bilibili/session"
VIDEO = "https://www.bilibili.com/video/BV1UhpK6RErH"
COOKIE = "SYNTHETIC_PR1_SESSION"
UPSTREAM_HEADERS = "SYNTHETIC_PR1_EXTRACTOR_HEADER"


@pytest.fixture
def scope(app, monkeypatch):
    session = app.state.bilibili_sessions
    session.state, session._cookies = "logged_in", {"SESSDATA": COOKIE}

    calls = {"cookie_reads": 0, "parts": [], "extract": [], "download": [], "probe": []}
    get_cookies = app.state.video_downloads.get_bilibili_cookies

    def current_cookies():
        calls["cookie_reads"] += 1
        return get_cookies()

    def read_parts(url, stop, proxy, *, cookies=None):
        calls["parts"].append(cookies)
        _, part = bilibili.video_identity(url)
        return bilibili.parts_from_info(
            {"bvid": "BV1UhpK6RErH", "title": "测试课程", "pages": [
                {"page": 1, "cid": 111, "part": "P1", "duration": 1},
                {"page": 2, "cid": 222, "part": "P2", "duration": 2},
            ]},
            part,
        )

    def extract(args, timeout, *, stop, input_text=None, **kwargs):
        if input_text is None:
            assert "-J" in args
            url = args[-1]
        else:
            assert Path(args[1]).name == "bilibili_streams.py" and "-J" not in args
            url = args[-2]
            private = json.loads(input_text)
            assert private == {"cookies": {"SESSDATA": COOKIE}, "cid": 222 if url.endswith("?p=2") else 111}
        calls["extract"].append(url)
        assert COOKIE not in json.dumps(args) and "--cookies" not in args and "--add-header" not in args
        info = {
            "id": "bili-test", "title": "原提取标题", "duration": 999,
            "cookies": UPSTREAM_HEADERS,
            "Buvid3": UPSTREAM_HEADERS,
            "formats": [{
                "format_id": "360", "url": "https://media.invalid/video.m4s", "height": 360,
                "ext": "mp4", "vcodec": "h264", "acodec": "aac",
                "http_headers": {"CoOkIe": UPSTREAM_HEADERS, "Authorization": UPSTREAM_HEADERS,
                                 "Referer": "https://www.bilibili.com/"},
            }],
            "requested_formats": [{"http_headers": {"Proxy-Authorization": UPSTREAM_HEADERS}}],
        }
        return json.dumps({"info": info} if input_text else info)

    monkeypatch.setattr(app.state.video_downloads, "get_bilibili_cookies", current_cookies)
    monkeypatch.setattr(metadata, "read_parts", read_parts)
    monkeypatch.setattr(metadata, "run_process", extract)
    return calls


@pytest.mark.parametrize(("mode", "session_used"), [(None, True), ("auto", True), ("anonymous", False)])
def test_bilibili_mode_survives_part_switch_and_task_parse(client, app, scope, monkeypatch, video_file,
                                                          mode, session_used):
    actual_process = download.run_process

    def download_or_probe(args, timeout, on_line=None, stop=None, input_text=None, **kwargs):
        if args[0] == "ffprobe":
            scope["probe"].append(args)
            return actual_process(args, timeout, stop=stop)
        origin = args[args.index("--load-info-json") + 1]
        folder = Path(args[args.index("--paths") + 1])
        if session_used:
            assert origin == "-" and input_text and not (folder / "source.info.json").exists()
            payload = input_text
        else:
            assert origin != "-" and input_text is None
            payload = Path(origin).read_text(encoding="utf8")
        info = json.loads(payload)
        assert COOKIE not in payload and UPSTREAM_HEADERS not in payload and COOKIE not in json.dumps(args)
        assert "cookies" not in info and info["formats"][0]["http_headers"] == {"Referer": "https://www.bilibili.com/"}
        assert info["requested_formats"][0]["http_headers"] == {}
        assert info["duration"] == 2 and info["title"].startswith("P2 ")
        assert args[args.index("--format-sort") + 1] == "res:360,hasaud"
        artifact = folder / "lecture-360P.mp4"
        shutil.copyfile(video_file, artifact)
        scope["download"].append(info)
        on_line("SF_FILE:" + json.dumps(str(artifact)))

    monkeypatch.setattr(download, "run_process", download_or_probe)
    choice = {} if mode is None else {"bilibili_mode": mode}
    one = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO, **choice})
    assert one.status_code == 200 and one.json()["source"]["cid"] == 111
    two = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO + "?p=2", **choice})
    assert two.status_code == 200 and two.json()["source"]["cid"] == 222
    assert two.json()["qualities"] == [360] and two.json()["duration"] == 2
    assert "media.invalid" not in two.text and COOKIE not in two.text and UPSTREAM_HEADERS not in two.text
    started = client.post(DOWNLOADS, json={"url": VIDEO + "?p=2", "quality": 360, **choice})
    assert started.status_code == 202
    assert started.json()["bilibili_mode"] == (mode or "auto")
    app.state.video_downloads.thread.join(10)
    result = client.get(f'{DOWNLOADS}/{started.json()["id"]}')
    assert result.status_code == 200
    job = result.json()
    assert job["status"] == "succeeded", job
    assert job["metadata"]["source"]["cid"] == 222 and job["metadata"]["selected_part"] == 2
    assert job["bilibili_mode"] == (mode or "auto")
    assert len(scope["download"]) == len(scope["probe"]) == 1
    assert scope["extract"] == [VIDEO + "?p=1", VIDEO + "?p=2", VIDEO + "?p=2"]
    assert scope["parts"] == [({"SESSDATA": COOKIE} if session_used else None)] * 3
    assert scope["cookie_reads"] == (3 if session_used else 0)
    assert Path(job["path"]).is_file()
    assert not (Path(job["path"]).parent / "source.info.json").exists()
    state = (Path(job["path"]).parent / "task.json").read_text(encoding="utf8")
    assert all(marker not in result.text and marker not in state for marker in (COOKIE, UPSTREAM_HEADERS))


def test_scope_is_limited_to_bilibili_and_logout_affects_next_operation(client, scope):
    other = client.post(f"{DOWNLOADS}/parse", json={"url": "https://bilibili.com.example.test/video"})
    assert other.status_code == 200
    assert scope["cookie_reads"] == 0 and scope["parts"] == []
    assert client.delete(SESSION).json()["state"] == "logged_out"
    response = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO + "?p=2"})
    assert response.status_code == 200
    assert scope["parts"] == [None]


def test_unknown_session_is_retained_but_not_sent_until_confirmed(client, app, scope, monkeypatch):
    from app.video_download.bilibili_session import BilibiliClient

    monkeypatch.setattr(BilibiliClient, "navigation", lambda *_: {"code": 0, "data": {"isLogin": "false"}})
    assert client.get(SESSION).json()["state"] == "unknown"
    assert app.state.bilibili_sessions.cookies() == {"SESSDATA": COOKIE}
    assert client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO}).status_code == 200
    assert scope["parts"] == [None]
    monkeypatch.setattr(BilibiliClient, "navigation", lambda *_: {"code": 0, "data": {"isLogin": True}})
    assert client.get(SESSION).json()["state"] == "logged_in"
    assert client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO}).status_code == 200
    assert scope["parts"] == [None, {"SESSDATA": COOKIE}]


@pytest.mark.parametrize("body", [{"bilibili_mode": "cookies"}, {"cookies": {"SESSDATA": COOKIE}}])
def test_api_does_not_accept_credentials_or_unlisted_mode(client, scope, body):
    for route in (f"{DOWNLOADS}/parse", DOWNLOADS):
        response = client.post(route, json={"url": VIDEO, **body})
        assert response.status_code == 422 and COOKIE not in response.text
    assert scope["cookie_reads"] == 0 and scope["parts"] == []


def test_parts_failure_does_not_retry_anonymously_or_start_extractor(client, app, scope, monkeypatch):
    attempts = []

    def rejected(url, stop, proxy, *, cookies=None):
        attempts.append(cookies)
        raise AppError("video_link_invalid", "B 站视频信息读取失败。")

    monkeypatch.setattr(metadata, "read_parts", rejected)
    response = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO})
    assert response.status_code == 400 and COOKIE not in response.text
    started = client.post(DOWNLOADS, json={"url": VIDEO, "quality": 360})
    assert started.status_code == 202
    app.state.video_downloads.thread.join(10)
    response = client.get(f'{DOWNLOADS}/{started.json()["id"]}')
    assert response.status_code == 200 and response.json()["status"] == "failed"
    assert COOKIE not in response.text and COOKIE not in json.dumps(app.state.video_downloads.current)
    assert all(COOKIE not in path.read_text(encoding="utf-8") for path in app.state.diagnostics.directory.glob("*.log"))
    assert attempts == [{"SESSDATA": COOKIE}, {"SESSDATA": COOKIE}]
    assert scope["extract"] == [] and not list(app.state.video_downloads.directory.rglob("source.info.json"))
