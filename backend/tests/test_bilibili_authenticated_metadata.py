"""Authenticated quality extraction is exercised with simulated Bilibili and synthetic session values only."""
from contextlib import contextmanager
import importlib
import io
import json
from pathlib import Path
import runpy
import shutil
import sys
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from app.errors import AppError
from app.video_download import bilibili, metadata, process

download = importlib.import_module("app.video_download.download")

DOWNLOADS = "/api/v1/video-downloads"
VIDEO_ID = "BV1UhpK6RErH"
VIDEO = f"https://www.bilibili.com/video/{VIDEO_ID}?p=2"
SESSION = "synthetic-PR1-account-cookie%2Copaque"
CSRF = "synthetic-PR1-account-csrf"
COOKIES = {"SESSDATA": SESSION, "bili_jct": CSRF}
AUTHORIZATION = "synthetic-PR1-http-auth"
SIGNATURE = "synthetic-PR1-transient-media-signature"
MEDIA = f"https://media.invalid/fixture.mp4?deadline=1700000000&upsig={SIGNATURE}"
WORKER = Path(bilibili.__file__).with_name("bilibili_streams.py")
ACCOUNT_QUERY = f"%53eSsDaTa={quote(SESSION, safe='')}&bili%5Fjct={CSRF}"


def parts_for(url, *args, **kwargs):
    _, selected = bilibili.video_identity(url)
    return bilibili.parts_from_info(
        {"bvid": VIDEO_ID, "title": "离线分 P 课程", "pages": [
            {"page": 1, "cid": 111, "part": "第一讲", "duration": 1},
            {"page": 2, "cid": 222, "part": "第二讲", "duration": 2},
        ]},
        selected,
    )


def worker_info():
    return {
        "id": VIDEO_ID + "_p2",
        "title": "抽流原始标题",
        "duration": 999,
        "webpage_url": f"{VIDEO}&{ACCOUNT_QUERY}",
        "original_url": f"{VIDEO}&{ACCOUNT_QUERY}",
        "thumbnail": f"https://image.invalid/still.png?width=320&{ACCOUNT_QUERY}",
        "cookies": f"SESSDATA={SESSION}",
        "http_headers": {"CoOkIe": f"SESSDATA={SESSION}", "Authorization": AUTHORIZATION},
        "formats": [{
            "format_id": "360", "url": MEDIA, "height": 360,
            "ext": "mp4", "vcodec": "h264", "acodec": "aac", "filesize": 1024,
            "http_headers": {
                "Proxy-Authorization": AUTHORIZATION,
                "REFERER": f"{VIDEO}&{ACCOUNT_QUERY}",
            },
        }],
        "requested_formats": [{
            "http_headers": {"Set-Cookie": f"bili_jct={CSRF}"},
            "fragments": [{"url": f"https://media.invalid/fragment.mp4?part=1&{ACCOUNT_QUERY}"}],
        }],
    }


def assert_no_secrets(value, *, allow_signature=False):
    for marker in (SESSION, quote(SESSION, safe=""), CSRF, AUTHORIZATION):
        assert marker not in value
    if not allow_signature:
        assert SIGNATURE not in value


@pytest.fixture
def private_session(app, monkeypatch):
    session = app.state.bilibili_sessions
    session.state, session._cookies = "logged_in", dict(COOKIES)
    monkeypatch.setattr(metadata, "read_parts", parts_for)
    return session


def test_authenticated_quality_and_download_use_separate_stdin_payloads(
        client, app, private_session, monkeypatch, video_file):
    extractions, downloads = [], []
    ffprobe = download.run_process

    def extract(args, timeout, *, stop, input_text=None):
        assert any(Path(item).name == WORKER.name for item in args)
        assert "-J" not in args and "--cookies" not in args and "--add-header" not in args
        assert_no_secrets(json.dumps(args))
        assert json.loads(input_text) == {"cookies": COOKIES, "cid": 222}
        extractions.append(args)
        return json.dumps({"info": worker_info()})

    def stream(args, timeout, on_line=None, stop=None, input_text=None):
        if args[0] == "ffprobe":
            return ffprobe(args, timeout, stop=stop)
        assert args[args.index("--load-info-json") + 1] == "-"
        assert_no_secrets(json.dumps(args))
        input_info = json.loads(input_text)
        assert_no_secrets(input_text, allow_signature=True)
        assert "webpage_url" not in input_info
        assert input_info["formats"][0]["url"] == MEDIA
        assert input_info["duration"] == 2 and input_info["title"].startswith("P2 ")
        assert args[args.index("--format-sort") + 1] == "res:360,hasaud"
        output = Path(args[args.index("--paths") + 1])
        assert not (output / "source.info.json").exists()
        task_json = (output / "task.json").read_text(encoding="utf-8")
        assert_no_secrets(task_json)
        artifact = output / "lecture-360P.mp4"
        shutil.copyfile(video_file, artifact)
        downloads.append(input_info)
        on_line("SF_FILE:" + json.dumps(str(artifact)))

    monkeypatch.setattr(metadata, "run_process", extract)
    monkeypatch.setattr(download, "run_process", stream)
    preview = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO})
    assert preview.status_code == 200
    parsed = preview.json()
    assert parsed["qualities"] == [360] and parsed["source"]["cid"] == 222
    assert parsed["duration"] == 2 and parsed["selected_part"] == 2
    assert parsed["thumbnail"] == "https://image.invalid/still.png"
    assert_no_secrets(preview.text)
    started = client.post(DOWNLOADS, json={"url": VIDEO, "quality": 360})
    assert started.status_code == 202
    app.state.video_downloads.thread.join(10)
    assert not app.state.video_downloads.thread.is_alive()
    final = client.get(f'{DOWNLOADS}/{started.json()["id"]}')
    assert final.status_code == 200 and final.json()["status"] == "succeeded", final.text
    assert len(extractions) == 2 and len(downloads) == 1
    assert final.json()["metadata"]["source"]["cid"] == 222
    assert Path(final.json()["path"]).is_file()
    assert_no_secrets(final.text)
    assert not list(app.state.video_downloads.directory.rglob("source.info.json"))


@pytest.mark.parametrize("failure", ["process_error", "malformed_protocol", "http_412"])
def test_authenticated_extractor_failure_never_falls_back_or_exposes_raw_output(
        client, app, private_session, monkeypatch, failure):
    calls = []

    def reject(args, timeout, *, stop, input_text=None):
        assert any(Path(item).name == WORKER.name for item in args)
        assert json.loads(input_text) == {"cookies": COOKIES, "cid": 222}
        calls.append(args)
        raw = f"HTTP Error 412: fixture {AUTHORIZATION} {SESSION} {MEDIA}"
        if failure == "process_error":
            raise AppError("video_download_failed", raw)
        if failure == "http_412":
            return json.dumps({"error": True, "status": 412, "untrusted_debug": raw})
        return raw + "\n{\"unfinished\":"

    def no_download(*args, **kwargs):
        pytest.fail("画质解析失败不应进入下载阶段")

    monkeypatch.setattr(metadata, "run_process", reject)
    monkeypatch.setattr(download, "run_process", no_download)
    response = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO})
    assert response.status_code >= 400 and response.json()["error"]["code"] == "video_parse_failed"
    if failure == "http_412":
        assert "HTTP 412" in response.json()["error"]["message"]
    assert_no_secrets(response.text)
    started = client.post(DOWNLOADS, json={"url": VIDEO, "quality": 360})
    assert started.status_code == 202
    app.state.video_downloads.thread.join(10)
    response = client.get(f'{DOWNLOADS}/{started.json()["id"]}')
    assert response.status_code == 200 and response.json()["status"] == "failed"
    assert len(calls) == 2
    assert_no_secrets(response.text)
    assert not list(app.state.video_downloads.directory.rglob("source.info.json"))
    logs = list(app.state.diagnostics.directory.glob("*.log"))
    assert logs
    for log in logs:
        assert_no_secrets(log.read_text(encoding="utf-8"))


def test_signed_media_url_never_appears_in_download_error_or_task_logs(
        client, app, private_session, monkeypatch):
    def extract(*args, **kwargs):
        return json.dumps({"info": worker_info()})

    calls = []

    def reject(args, timeout, on_line=None, stop=None, input_text=None):
        assert input_text and SIGNATURE in input_text
        assert_no_secrets(input_text, allow_signature=True)
        calls.append(args)
        raise AppError("video_download_failed", f"HTTP Error 412: {MEDIA}")

    monkeypatch.setattr(metadata, "run_process", extract)
    monkeypatch.setattr(download, "run_process", reject)
    started = client.post(DOWNLOADS, json={"url": VIDEO, "quality": 360})
    assert started.status_code == 202
    app.state.video_downloads.thread.join(10)
    response = client.get(f'{DOWNLOADS}/{started.json()["id"]}')
    assert response.status_code == 200 and response.json()["status"] == "failed"
    assert len(calls) == 1
    assert_no_secrets(response.text)
    for log in app.state.diagnostics.directory.glob("*.log"):
        assert_no_secrets(log.read_text(encoding="utf-8"))
    for state in app.state.video_downloads.directory.rglob("task.json"):
        assert_no_secrets(state.read_text(encoding="utf-8"))


def test_explicit_anonymous_never_uses_authenticated_quality_worker(
        client, app, private_session, monkeypatch):
    calls = []

    def reject(args, timeout, *, stop, input_text=None):
        assert "-J" in args and not input_text
        assert all(Path(item).name != WORKER.name for item in args)
        assert_no_secrets(json.dumps(args))
        calls.append(args)
        raise AppError("video_download_failed", "ERROR: HTTP Error 412: Precondition Failed")

    monkeypatch.setattr(metadata, "run_process", reject)
    response = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO, "bilibili_mode": "anonymous"})
    assert response.status_code >= 400 and "error" in response.json()
    assert len(calls) == 1
    assert_no_secrets(response.text)


def test_locked_ytdlp_loads_safe_info_from_stdin_without_real_network():
    # --simulate + get-id only parses generated metadata, never downloads the fixture URL.
    info = worker_info()
    for key in ("webpage_url", "original_url", "cookies", "http_headers", "requested_formats", "thumbnail"):
        info.pop(key)
    info["formats"][0].pop("http_headers")
    output = process.run_process(
        [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-update", "--no-cache-dir",
         "--simulate", "--no-check-formats", "--get-id", "--load-info-json", "-"],
        15, input_text=json.dumps(info),
    )
    assert output.strip() == info["id"]


def page_body(play_from_page=True):
    initial = {"videoData": {
        "bvid": VIDEO_ID, "title": "合成分 P 视频", "aid": 12345, "cid": 111,
        "pages": [{"page": 1, "cid": 111}, {"page": 2, "cid": 222}],
    }}
    play = {"data": {
        "timelength": 2000,
        "support_formats": [{"quality": 16, "new_description": "360p"}],
        "dash": {"video": [{
            "baseUrl": MEDIA, "id": 16, "width": 640, "height": 360,
            "bandwidth": 300000, "mimeType": "video/mp4", "codecs": "avc1.64001e",
        }]},
    }}
    page = f"<script>window.__INITIAL_STATE__={json.dumps(initial)};</script>"
    if play_from_page:
        page += f"<script>window.__playinfo__={json.dumps(play)};</script>"
    return page, play


@pytest.mark.parametrize(("page_status", "play_from_page"), [(200, True), (200, False), (302, True), (412, True)])
def test_authenticated_real_extractor_guards_transport_and_script_output(
        monkeypatch, capsys, page_status, play_from_page):
    # Run the actual script entry point with the pinned extractor and a fake transport,
    # so a change to yt-dlp's first-page/API behavior is visible without a real request.
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor.bilibili import BiliBiliIE

    monkeypatch.setattr(BiliBiliIE, "_wbi_key_cache", {})
    page, play = page_body(play_from_page)

    def no_unscoped_request(*args, **kwargs):
        pytest.fail("带登录会话的 worker 不应使用普通网络出口或访问其它域")

    class Pool:
        def request(self, method, url, **kwargs):
            if hasattr(url, "url"):
                url = url.url
            parsed = urlsplit(url)
            calls.append((method, url, kwargs))
            assert method == "GET" and parsed.scheme == "https"
            assert parsed.port in (None, 443)
            assert parsed.hostname in {"www.bilibili.com", "api.bilibili.com"}
            assert kwargs["redirect"] is False
            assert kwargs["retries"] is False
            sent = {key.casefold(): value for key, value in kwargs["headers"].items()}
            assert f"SESSDATA={SESSION}" in sent.get("cookie", "")
            if parsed.hostname == "www.bilibili.com":
                assert parsed.path == f"/video/{VIDEO_ID}" and parse_qs(parsed.query) == {"p": ["2"]}
                code = page_status
                raw = page.encode()
                headers = {"Content-Type": "text/html; charset=utf-8"}
                if code != 200:
                    headers.update({"Set-Cookie": f"SESSDATA={SESSION}",
                                    "Location": f"https://other.invalid/fixture?token={AUTHORIZATION}"})
            else:
                code = 200
                if parsed.path == "/x/player/pagelist":
                    data = [{"page": 1, "cid": 111, "part": "第一讲"},
                            {"page": 2, "cid": 222, "part": "第二讲"}]
                elif parsed.path == "/x/web-interface/nav":
                    data = {"wbi_img": {"img_url": "https://image.invalid/" + "a" * 32 + ".png",
                                        "sub_url": "https://image.invalid/" + "b" * 32 + ".png"}}
                elif parsed.path == "/x/player/wbi/playurl":
                    query = parse_qs(parsed.query)
                    assert query["cid"] == ["222"] and query["bvid"] == [VIDEO_ID]
                    data = play["data"]
                else:
                    pytest.fail("画质提取不应该扩展登录请求的范围")
                raw = json.dumps({"code": 0, "data": data}).encode()
                headers = {"Content-Type": "application/json"}
            reply = io.BytesIO(raw)
            reply.status, reply.headers, reply.url = code, headers, url
            reply.geturl = lambda: url
            return reply

    calls = []

    @contextmanager
    def pool(proxy):
        assert proxy == ""
        yield Pool()

    monkeypatch.setattr(YoutubeDL, "urlopen", no_unscoped_request)
    monkeypatch.syspath_prepend(str(WORKER.parent))
    monkeypatch.setitem(sys.modules, "bilibili", bilibili)
    monkeypatch.setattr(bilibili, "_view_pool", pool)
    monkeypatch.setattr(sys, "argv", [str(WORKER), VIDEO, ""])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cookies": COOKIES, "cid": 222})))
    runpy.run_path(str(WORKER), run_name="__main__")
    out, stderr = capsys.readouterr()
    assert_no_secrets(out, allow_signature=page_status == 200)
    assert_no_secrets(stderr)
    info = json.loads(out)
    assert calls[0][1] == VIDEO
    if page_status == 200:
        assert info["info"]["formats"][0]["height"] == 360
        assert info["info"]["formats"][0]["url"] == MEDIA
        assert "error" not in info
        paths = [urlsplit(url).path for method, url, options in calls]
        assert ("/x/player/wbi/playurl" in paths) is (not play_from_page)
    else:
        assert info == {"error": True, "status": page_status}
        assert len(calls) == 1
