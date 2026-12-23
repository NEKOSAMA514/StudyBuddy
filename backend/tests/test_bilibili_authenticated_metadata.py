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
from app.video_download import bilibili, bilibili_streams, metadata, process

download = importlib.import_module("app.video_download.download")

DOWNLOADS = "/api/v1/video-downloads"
VIDEO_ID = "BV1UhpK6RErH"
VIDEO = f"https://www.bilibili.com/video/{VIDEO_ID}?p=2"
SESSION = "synthetic-PR1-account-cookie%2Copaque"
CSRF = "synthetic-PR1-account-csrf"
COOKIES = {"SESSDATA": SESSION, "bili_jct": CSRF, "DedeUserID": "734857219", "buvid3": "synthetic-device/A"}
AUTHORIZATION = "synthetic-PR1-http-auth"
SIGNATURE = "synthetic-PR1-transient-media-signature"
MEDIA = (f"https://cdn.bilivideo.com/fixture.mp4?deadline=1700000000&mid=734857219"
         f"&buvid=synthetic-device%2fA&upsig={SIGNATURE}%2bA&tag=a&tag=b&empty=")
WORKER = Path(bilibili.__file__).with_name("bilibili_streams.py")
ACCOUNT_QUERY = f"%53eSsDaTa={quote(SESSION, safe='')}&bili%5Fjct={CSRF}"
PARTNER_HOST = "upos-hz-mirrorakam.akamaized.net"
PARTNER_QUERY = f"upsig={SIGNATURE}%2bA&mid=734857219&tag=a&tag=b&empty="
PARTNER_MEDIA = f"https://{PARTNER_HOST}/fixture.mp4?{PARTNER_QUERY}"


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
        assert "734857219" not in value and "synthetic-device" not in value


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

    def extract(args, timeout, *, stop, input_text=None, **kwargs):
        assert any(Path(item).name == WORKER.name for item in args)
        assert "-J" not in args and "--cookies" not in args and "--add-header" not in args
        assert_no_secrets(json.dumps(args))
        assert json.loads(input_text) == {"cookies": COOKIES, "cid": 222}
        extractions.append(args)
        return json.dumps({"info": worker_info()})

    def stream(args, timeout, on_line=None, stop=None, input_text=None, **kwargs):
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


@pytest.mark.parametrize(("failure", "status"), [
    ("process_error", None), ("malformed_protocol", None),
    ("http", 301), ("http", 302), ("http", 307), ("http", 412),
])
def test_authenticated_extractor_failure_never_falls_back_or_exposes_raw_output(
        client, app, private_session, monkeypatch, failure, status):
    calls = []

    def reject(args, timeout, *, stop, input_text=None, **kwargs):
        assert any(Path(item).name == WORKER.name for item in args)
        assert json.loads(input_text) == {"cookies": COOKIES, "cid": 222}
        calls.append(args)
        raw = f"HTTP Error 412: fixture {AUTHORIZATION} {SESSION} {MEDIA}"
        if failure == "process_error":
            raise AppError("video_download_failed", raw)
        if failure == "http":
            return json.dumps({
                "error": True, "status": status, "untrusted_debug": raw,
                "location": f"https://other.invalid/redirect-fixture?token={AUTHORIZATION}",
            })
        return raw + "\n{\"unfinished\":"

    def no_download(*args, **kwargs):
        pytest.fail("画质解析失败不应进入下载阶段")

    monkeypatch.setattr(metadata, "run_process", reject)
    monkeypatch.setattr(download, "run_process", no_download)
    response = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO})
    assert response.status_code >= 400 and response.json()["error"]["code"] == "video_parse_failed"
    if status is not None:
        assert f"HTTP {status}" in response.json()["error"]["message"]
        if 300 <= status < 400:
            assert "重定向" in response.json()["error"]["message"]
    assert "redirect-fixture" not in response.text
    assert_no_secrets(response.text)
    started = client.post(DOWNLOADS, json={"url": VIDEO, "quality": 360})
    assert started.status_code == 202
    app.state.video_downloads.thread.join(10)
    response = client.get(f'{DOWNLOADS}/{started.json()["id"]}')
    assert response.status_code == 200 and response.json()["status"] == "failed"
    assert len(calls) == 2
    assert "redirect-fixture" not in response.text
    assert_no_secrets(response.text)
    assert not list(app.state.video_downloads.directory.rglob("source.info.json"))
    if status is not None:
        assert f"HTTP {status}" in response.json()["error"]["message"]
    logs = list(app.state.diagnostics.directory.glob("*.log"))
    assert logs
    for log in logs:
        report = log.read_text(encoding="utf-8")
        if status is not None:
            assert f"HTTP {status}" in report
        assert "redirect-fixture" not in report
        assert_no_secrets(report)


@pytest.mark.parametrize("reason", [None, "format_unavailable"])
def test_signed_media_url_never_appears_in_download_error_or_task_logs(
        client, app, private_session, monkeypatch, reason):
    def extract(*args, **kwargs):
        return json.dumps({"info": worker_info()})

    calls = []

    def reject(args, timeout, on_line=None, stop=None, input_text=None, **kwargs):
        assert input_text and SIGNATURE in input_text
        assert_no_secrets(input_text, allow_signature=True)
        calls.append(args)
        raise AppError("video_download_failed", f"HTTP Error 412: {MEDIA}", reason=reason)

    monkeypatch.setattr(metadata, "run_process", extract)
    monkeypatch.setattr(download, "run_process", reject)
    started = client.post(DOWNLOADS, json={"url": VIDEO, "quality": 360})
    assert started.status_code == 202
    app.state.video_downloads.thread.join(10)
    response = client.get(f'{DOWNLOADS}/{started.json()["id"]}')
    assert response.status_code == 200 and response.json()["status"] == "failed"
    assert len(calls) == 1
    if reason:
        error = response.json()["error"]
        assert error["reason"] == reason and "画质不可用" in error["message"]
    assert_no_secrets(response.text)
    for log in app.state.diagnostics.directory.glob("*.log"):
        assert_no_secrets(log.read_text(encoding="utf-8"))
    for state in app.state.video_downloads.directory.rglob("task.json"):
        assert_no_secrets(state.read_text(encoding="utf-8"))


def test_explicit_anonymous_never_uses_authenticated_quality_worker(
        client, app, private_session, monkeypatch):
    calls = []

    def reject(args, timeout, *, stop, input_text=None, **kwargs):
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


def page_body(parts, selected, play_from_page):
    pages = [{"page": number, "cid": number * 111, "part": f"P{number}"}
             for number in range(1, parts + 1)]
    initial = {"videoData": {
        "bvid": VIDEO_ID, "title": "合成分 P 视频", "aid": 12345,
        "cid": selected * 111, "pages": pages,
    }}
    media_url = f"https://{PARTNER_HOST}/p{selected}.mp4?{PARTNER_QUERY}"
    play = {"data": {
        "timelength": selected * 1000,
        "support_formats": [{"quality": 16, "new_description": "360p"}],
        "dash": {"video": [{
            "baseUrl": media_url, "id": 16, "width": 640, "height": 360,
            "bandwidth": 300000, "mimeType": "video/mp4", "codecs": "avc1.64001e",
        }]},
    }}
    page = f"<script>window.__INITIAL_STATE__={json.dumps(initial)};</script>"
    if play_from_page:
        page += f"<script>window.__playinfo__={json.dumps(play)};</script>"
    return page, pages, play, media_url


def run_real_worker_with_fake_pool(monkeypatch, capsys, url, cid, fake_pool):
    # Exercise the actual script entry point and the pinned extractor without real requests.
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor.bilibili import BiliBiliIE

    def no_unscoped_request(*args, **kwargs):
        pytest.fail("带登录会话的 worker 不应该使用通用网络请求")

    @contextmanager
    def pool(proxy):
        assert proxy == ""
        yield fake_pool

    monkeypatch.setattr(BiliBiliIE, "_wbi_key_cache", {})
    monkeypatch.setattr(YoutubeDL, "urlopen", no_unscoped_request)
    monkeypatch.syspath_prepend(str(WORKER.parent))
    monkeypatch.setitem(sys.modules, "bilibili", bilibili)
    monkeypatch.setattr(bilibili, "_view_pool", pool)
    monkeypatch.setattr(sys, "argv", [str(WORKER), url, ""])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cookies": COOKIES, "cid": cid})))
    runpy.run_path(str(WORKER), run_name="__main__")
    return capsys.readouterr()


def fixture_reply(raw, status, headers, url):
    reply = io.BytesIO(raw)
    reply.status, reply.headers, reply.url = status, headers, url
    reply.geturl = lambda: url
    return reply


def assert_scoped_get(method, url, options):
    parsed = urlsplit(url)
    assert method == "GET" and parsed.scheme == "https"
    assert parsed.port in (None, 443)
    assert parsed.hostname in {"www.bilibili.com", "api.bilibili.com"}
    assert options["redirect"] is False
    assert options["retries"] is False
    sent = {key.casefold(): value for key, value in options["headers"].items()}
    assert sent["user-agent"] == bilibili_streams.USER_AGENT
    assert f"SESSDATA={SESSION}" in sent.get("cookie", "")
    return parsed


@pytest.mark.parametrize("input_slash", ["", "/"])
@pytest.mark.parametrize(("parts", "selected"), [(1, 1), (2, 1), (2, 2)])
@pytest.mark.parametrize("play_from_page", [True, False])
def test_authenticated_video_page_is_canonicalized_before_network_and_retains_part(
        monkeypatch, capsys, input_slash, parts, selected, play_from_page):
    url = f"https://www.bilibili.com/video/{VIDEO_ID}{input_slash}?p={selected}"
    canonical = f"https://www.bilibili.com/video/{VIDEO_ID}/?p={selected}"
    cid = selected * 111
    page, pages, play, media_url = page_body(parts, selected, play_from_page)
    calls = []

    class Pool:
        def request(self, method, url, **options):
            parsed = assert_scoped_get(method, url, options)
            assert options["headers"]["Referer"] == canonical
            calls.append(url)
            if parsed.hostname == "www.bilibili.com":
                if url != canonical:
                    # Model the user's observed upstream redirect for a slashless page URL.
                    return fixture_reply(b"", 301, {"Location": canonical}, url)
                return fixture_reply(page.encode(), 200, {"Content-Type": "text/html; charset=utf-8"}, url)
            if parsed.path == "/x/player/pagelist":
                data = pages
            elif parsed.path == "/x/web-interface/nav":
                data = {"wbi_img": {"img_url": "https://image.invalid/" + "a" * 32 + ".png",
                                    "sub_url": "https://image.invalid/" + "b" * 32 + ".png"}}
            elif parsed.path == "/x/player/wbi/playurl":
                query = parse_qs(parsed.query)
                assert query["cid"] == [str(cid)] and query["bvid"] == [VIDEO_ID]
                data = play["data"]
            else:
                pytest.fail("画质提取不应该扩大登录请求的范围")
            return fixture_reply(json.dumps({"code": 0, "data": data}).encode(), 200,
                                 {"Content-Type": "application/json"}, url)

    out, stderr = run_real_worker_with_fake_pool(monkeypatch, capsys, url, cid, Pool())
    assert_no_secrets(out, allow_signature=True)
    assert_no_secrets(stderr)
    assert calls and calls[0] == canonical
    assert [url for url in calls if urlsplit(url).hostname == "www.bilibili.com"] == [canonical]
    info = json.loads(out)["info"]
    assert info["id"] == f"{VIDEO_ID}_p{selected}"
    assert info["duration"] == selected
    assert info["formats"][0]["height"] == 360 and info["formats"][0]["url"] == media_url
    headers = {key.casefold(): value for key, value in info["formats"][0]["http_headers"].items()}
    assert headers["user-agent"] == bilibili_streams.USER_AGENT
    assert headers["referer"] == canonical
    assert "cookie" not in headers and "authorization" not in headers
    assert info["formats"][0]["downloader_options"]["http_chunk_size"] > 0

    # 验证读回私有快照后，真实 HTTP 下载器仍使用同一 UA 和上游的分块配置。
    if play_from_page and parts == selected == 1 and input_slash == "/":
        from yt_dlp import YoutubeDL, parse_options
        from yt_dlp.downloader.http import HttpFD

        class Captured(Exception):
            pass

        class OfflineLoader(YoutubeDL):
            def process_info(self, selected_format):
                with pytest.raises(Captured):
                    HttpFD(self, {"continuedl": False}).real_download("-", selected_format)

            def urlopen(self, request):
                assert request.url == media_url
                assert request.headers["User-Agent"] == bilibili_streams.USER_AGENT
                assert request.headers["Referer"] == canonical
                assert "Cookie" not in request.headers and "Authorization" not in request.headers
                assert request.headers["Range"].startswith("bytes=0-") and request.headers["Range"][-1].isdigit()
                raise Captured()

        cli = parse_options([*process.downloader_args("", VIDEO)[3:], "--quiet", "--format", process.format_selector(),
                             "--load-info-json", "-"]).ydl_opts
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(info)))
        with OfflineLoader(cli, auto_init=False) as loader:
            assert loader.download_with_info_file("-") == 0
    paths = [urlsplit(url).path for url in calls]
    assert ("/x/player/wbi/playurl" in paths) is (not play_from_page)


@pytest.mark.parametrize(("status", "location"), [
    (301, "https://other.invalid/fixture"),
    (302, f"https://www.bilibili.com:8443/video/{VIDEO_ID}/?p=2"),
    (302, f"http://www.bilibili.com/video/{VIDEO_ID}/?p=2"),
    (307, f"https://www.bilibili.com/video/{VIDEO_ID}/?p=1"),
    (308, f"https://www.bilibili.com/video/{VIDEO_ID}/?p=2"),
    (412, "https://other.invalid/fixture"),
])
def test_authenticated_video_page_does_not_follow_location_or_expose_it(
        monkeypatch, capsys, status, location):
    canonical = f"https://www.bilibili.com/video/{VIDEO_ID}/?p=2"
    calls = []

    class Pool:
        def request(self, method, url, **options):
            calls.append(url)
            assert_scoped_get(method, url, options)
            assert url == canonical
            separator = "&" if "?" in location else "?"
            return fixture_reply(b"", status, {
                "Set-Cookie": f"SESSDATA={SESSION}",
                "Location": f"{location}{separator}synthetic_location={AUTHORIZATION}",
            }, url)

    out, stderr = run_real_worker_with_fake_pool(monkeypatch, capsys, VIDEO, 222, Pool())
    assert calls == [canonical]
    assert json.loads(out) == {"error": True, "status": status, "reason": "upstream_http"}
    assert_no_secrets(out)
    assert_no_secrets(stderr)
    assert "synthetic_location" not in out + stderr


@pytest.mark.parametrize("url", [
    f"https://www.bilibili.com/video/{VIDEO_ID}//?p=1",
    f"https://www.bilibili.com:8443/video/{VIDEO_ID}/?p=1",
    f"https://www.bilibili.com/video/{VIDEO_ID}/?p=1&p=2",
])
def test_canonicalization_does_not_open_up_path_port_or_part_validation(monkeypatch, capsys, url):
    class Pool:
        def request(self, *args, **kwargs):
            pytest.fail("不得向校验不合格的目标发送请求")

    out, stderr = run_real_worker_with_fake_pool(monkeypatch, capsys, url, 111, Pool())
    assert json.loads(out)["error"] is True
    assert_no_secrets(out)
    assert_no_secrets(stderr)

@pytest.mark.parametrize(("pagelist_status", "scenario"), [
    (200, "playurl"), (503, "playurl"), (200, "cid_mismatch"), (200, "page_error"),
])
def test_authenticated_platform_http_200_business_rejection_reaches_parse_api(
        client, private_session, monkeypatch, capsys, pagelist_status, scenario):
    html, pages, _, _ = page_body(2, 2, False)
    if scenario == "cid_mismatch":
        html = html.replace('"cid": 222', '"cid": 777')
    calls = []

    class Pool:
        def request(self, method, url, **options):
            parsed = assert_scoped_get(method, url, options)
            calls.append(parsed.path)
            if parsed.hostname == "www.bilibili.com":
                if scenario == "page_error":
                    return fixture_reply(b'{"code": -412}', 200, {"Content-Type": "application/json"}, url)
                return fixture_reply(html.encode(), 200, {"Content-Type": "text/html; charset=utf-8"}, url)
            if parsed.path == "/x/player/pagelist":
                if pagelist_status == 503:
                    return fixture_reply(b"", 503, {}, url)
                body = {"code": 0, "data": pages}
            elif parsed.path == "/x/web-interface/nav":
                body = {"code": -101 if scenario == "cid_mismatch" else 0, "data": {"wbi_img": {
                    "img_url": "https://image.invalid/" + "a" * 32 + ".png",
                    "sub_url": "https://image.invalid/" + "b" * 32 + ".png",
                }}}
            elif parsed.path == "/x/web-interface/wbi/view/detail" and scenario == "page_error":
                body = {"code": 0, "data": {"View": {}}}
            elif parsed.path == "/x/player/wbi/playurl":
                assert scenario == "playurl", "CID 不符或页面失败时不能向取流端点发送请求"
                assert parse_qs(parsed.query)["cid"] == ["222"]
                body = {"code": -412, "message": f"private upstream reply {AUTHORIZATION}"}
            else:
                pytest.fail("画质读取不应扩大登录请求范围")
            return fixture_reply(json.dumps(body).encode(), 200, {"Content-Type": "application/json"}, url)

    def worker(args, timeout, *, input_text, **kwargs):
        private = json.loads(input_text)
        assert private["cookies"] == COOKIES
        with monkeypatch.context() as scoped:
            out, stderr = run_real_worker_with_fake_pool(scoped, capsys, args[2], private["cid"], Pool())
        assert_no_secrets(out + stderr)
        return out

    monkeypatch.setattr(metadata, "run_process", worker)
    response = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO})
    assert response.status_code == (500 if scenario == "cid_mismatch" else 502)
    reference = response.json()["error"]
    assert reference["reason"] == ("unexpected" if scenario == "cid_mismatch" else "provider_rejected")
    assert reference["stage"] == "stream_metadata"
    assert "upstream_status" not in reference
    if scenario == "cid_mismatch":
        assert "provider_code" not in reference and "/x/player/wbi/playurl" not in calls
        assert "/x/web-interface/nav" in calls
    else:
        assert reference["provider_code"] == -412
        if scenario == "page_error":
            assert "/x/web-interface/wbi/view/detail" in calls
        else:
            assert calls.index("/x/player/pagelist") < calls.index("/x/web-interface/nav") < calls.index("/x/player/wbi/playurl")
    assert_no_secrets(response.text)


def test_authenticated_page_explicit_login_is_not_http_403(client, private_session, monkeypatch, capsys):
    class Pool:
        def request(self, method, url, **options):
            target = assert_scoped_get(method, url, options)
            assert target.hostname == "www.bilibili.com"
            html = '<script>window.__INITIAL_STATE__={"error":{"trueCode":-403}};</script>'
            return fixture_reply(html.encode(), 200, {"Content-Type": "text/html"}, url)

    def worker(args, timeout, *, input_text, **kwargs):
        with monkeypatch.context() as scoped:
            out, stderr = run_real_worker_with_fake_pool(scoped, capsys, args[2], json.loads(input_text)["cid"], Pool())
        assert_no_secrets(out + stderr)
        return out

    monkeypatch.setattr(metadata, "run_process", worker)
    response = client.post(f"{DOWNLOADS}/parse", json={"url": VIDEO})
    assert response.status_code == 502
    error = response.json()["error"]
    assert error["stage"] == "stream_metadata" and error["reason"] == "login_required"
    assert {"upstream_status", "provider_code"}.isdisjoint(error)
    assert_no_secrets(response.text)
    assert private_session.state == "logged_in"


def test_media_ids_are_scoped_to_private_cdn_transfer_and_never_allow_session_values():
    from app.video_download.bilibili_streams import sanitize_info

    query = "mid=734857219&buvid=synthetic-device%2fA&tag=a&tag=b"
    url = f"https://cdn.bilivideo.com/clip?{query}"
    unsafe = f"{url}&opaque={quote(SESSION, safe='')}"
    other = f"https://cdn.bilivideo.com.example.invalid/clip?{query}"
    shared_cdn = f"https://media.akamaized.net/clip?upsig={SIGNATURE}%2bA&tag=a&tag=b&empty="
    info = {"formats": [{"url": url}, {"url": unsafe}, {"url": other}, {"url": shared_cdn}], "thumbnail": url}
    private = sanitize_info(info, COOKIES, for_download=True)
    assert private["formats"][0]["url"] == url
    assert private["formats"][1]["url"] == ""
    assert private["formats"][2]["url"] == ""
    assert private["formats"][3]["url"] == shared_cdn
    assert query not in private["thumbnail"]
    assert query not in sanitize_info(info, COOKIES)["formats"][0]["url"]


@pytest.mark.parametrize("usable", [True, False])
def test_authenticated_damaged_url_or_fragment_does_not_advertise_quality(private_session, monkeypatch, usable):
    raw = worker_info()
    valid = raw["formats"][0]
    rejected = [
        {**valid, "format_id": "insecure", "height": 720, "url": "http://cdn.bilivideo.com/clip"},
        {**valid, "format_id": "relative-host", "height": 1080, "url": "//cdn.bilivideo.com/clip"},
        {**valid, "format_id": "scope", "height": 1440,
         "url": "https://media.akamaized.net/fixture?mid=734857219"},
        {**valid, "format_id": "broken-fragment", "height": 2160,
         "fragment_base_url": "https://media.akamaized.net/",
         "fragments": [{"path": f"chunk.m4s?token={quote(SESSION, safe='')}"}]},
    ]
    raw["formats"] = [*([valid] if usable else []), *rejected]
    monkeypatch.setattr(metadata, "run_process", lambda *a, **kw: json.dumps({"info": raw}))
    captured = []
    options = {"bilibili_cookies": COOKIES, "capture_authenticated_info": captured.append}
    if not usable:
        with pytest.raises(AppError) as exc:
            metadata.parse_video(VIDEO, **options)
        assert exc.value.details["reason"] == "no_formats"
        assert not captured
        return
    assert metadata.parse_video(VIDEO, **options)["qualities"] == [360]
    assert [fmt["url"] for fmt in json.loads(captured[0])["formats"]] == [MEDIA]
    assert_no_secrets(captured[0], allow_signature=True)


def test_partner_uid_survives_both_scoped_sanitizers_but_is_not_public(private_session, monkeypatch):
    payload = worker_info()
    payload["formats"][0]["url"] = PARTNER_MEDIA
    assert bilibili_streams.sanitize_info(payload, COOKIES, for_download=True)["formats"][0]["url"] == ""
    sanitized = bilibili_streams.sanitize_info(payload, COOKIES, for_download=True, _scoped_bili_source=True)
    assert sanitized["formats"][0]["url"] == PARTNER_MEDIA
    monkeypatch.setattr(metadata, "run_process", lambda *a, **kw: json.dumps({"info": sanitized}))
    captured = []
    parsed = metadata.parse_video(VIDEO, bilibili_cookies=COOKIES, capture_authenticated_info=captured.append)
    assert parsed["qualities"] == [360]
    fmt = json.loads(captured[0])["formats"][0]
    assert fmt["url"] == PARTNER_MEDIA
    assert fmt["http_headers"] == {"REFERER": VIDEO}
    assert_no_secrets(captured[0], allow_signature=True)
    assert_no_secrets(json.dumps(parsed))


@pytest.mark.parametrize("url", [
    f"https://other.akamaized.net/fixture.mp4?{PARTNER_QUERY}",
    f"https://child.{PARTNER_HOST}/fixture.mp4?{PARTNER_QUERY}",
    f"https://{PARTNER_HOST}.example.invalid/fixture.mp4?{PARTNER_QUERY}",
    f"http://{PARTNER_HOST}/fixture.mp4?{PARTNER_QUERY}",
    f"https://{PARTNER_HOST}:8443/fixture.mp4?{PARTNER_QUERY}",
    PARTNER_MEDIA + "&buvid=synthetic-device%2fA",
    PARTNER_MEDIA + "&other=734857219",
    PARTNER_MEDIA + f"&opaque={quote(SESSION, safe='')}",
    PARTNER_MEDIA + f"&{ACCOUNT_QUERY}",
    PARTNER_MEDIA + f"&Authorization={AUTHORIZATION}",
])
def test_partner_scope_does_not_widen_hosts_or_credential_exceptions(url):
    private = bilibili_streams.sanitize_info({"formats": [{"url": url}]}, COOKIES, for_download=True,
                                             _scoped_bili_source=True)
    assert private["formats"][0]["url"] == ""


def test_partner_mid_requires_ascii_numeric_and_no_other_credential_collision():
    for uid, secret in (("not-a-number", SESSION), ("734857219", "734857219")):
        cookies = {**COOKIES, "DedeUserID": uid, "SESSDATA": secret}
        media = f"https://{PARTNER_HOST}/fixture.mp4?mid={uid}&upsig={SIGNATURE}"
        private = bilibili_streams.sanitize_info({"formats": [{"url": media}]}, cookies, for_download=True,
                                                 _scoped_bili_source=True)
        assert private["formats"][0]["url"] == ""
