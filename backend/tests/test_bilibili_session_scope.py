"""PR1 只复用本地确认过的 B 站会话，本测试不访问真实 B 站。"""
from contextlib import contextmanager
import io
import json
import threading
import time

import pytest

from app.errors import AppError
from app.video_download import bilibili, bilibili_session, process


VIDEO = "https://www.bilibili.com/video/BV1UhpK6RErH"
COOKIE = "unit-session%2Copaque"
COOKIES = {"SESSDATA": COOKIE, "buvid3": "unit-fingerprint"}
PARTS = {"code": 0, "data": {"bvid": "BV1UhpK6RErH", "pages": [
    {"page": 1, "cid": 123, "duration": 60},
    {"page": 2, "cid": 456, "duration": 90},
]}}


@pytest.mark.parametrize("status", [200, 302])
def test_only_fixed_https_view_gets_cookie_and_redirects_are_disabled(monkeypatch, status):
    import yt_dlp

    short = "https://b23.tv/offline-test"
    requests = []

    class Downloader:
        def __init__(self, options):
            assert options["proxy"] == "socks5h://proxy.test:1080"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def urlopen(self, request):
            requests.append(request.url)
            assert request.url == short
            assert not request.headers.get("Cookie")
            response = io.BytesIO(b"")
            response.url = VIDEO + "?p=2"
            return response

    class Pool:
        def request(self, method, url, **options):
            requests.append(url)
            assert method == "GET"
            assert url == "https://api.bilibili.com/x/web-interface/view?bvid=BV1UhpK6RErH"
            assert options["redirect"] is False
            assert options["retries"] is False
            assert options["headers"]["Cookie"] == f"SESSDATA={COOKIE}; buvid3=unit-fingerprint"
            response = io.BytesIO(json.dumps(PARTS).encode())
            response.status = status
            response.headers = {"Location": "https://other.invalid/credential-sink"}
            return response

    @contextmanager
    def pool(proxy):
        assert proxy == "socks5h://proxy.test:1080"
        yield Pool()

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Downloader)
    monkeypatch.setattr(bilibili, "_view_pool", pool)
    cookies = {**COOKIES, "bili_jct": "bad\r\nX-Extra: fixture", "unknown": "not-allowed"}
    if status == 200:
        result = bilibili._read(short, "socks5h://proxy.test:1080", cookies=cookies)
        assert result["source"]["cid"] == 456 and result["selected_part"] == 2
    else:
        with pytest.raises(ValueError, match="无法读取"):
            bilibili._read(short, "socks5h://proxy.test:1080", cookies=cookies)
    assert requests == [short, bilibili.VIEW_URL + "?bvid=BV1UhpK6RErH"]


@pytest.mark.parametrize(("proxy", "pool_name"), [
    ("", "PoolManager"),
    ("http://proxy.test:7890", "ProxyManager"),
    ("https://proxy.test:7890", "ProxyManager"),
    ("socks5://proxy.test:1080", "SocksProxyManager"),
    ("socks5h://proxy.test:1080", "SocksProxyManager"),
])
def test_locked_proxy_handlers_preserve_tls_verification(proxy, pool_name):
    with bilibili._view_pool(proxy) as pool:
        assert type(pool).__name__ == pool_name
        context = pool.connection_pool_kw["ssl_context"]
        assert context.check_hostname and context.verify_mode
        assert context.keylog_filename is None
        if proxy.startswith("socks"):
            assert pool.connection_pool_kw["_socks_options"]["rdns"] is proxy.startswith("socks5h")


def test_bad_cookie_is_not_sent_and_does_not_enable_auth():
    assert not bilibili.download_cookie_snapshot({"SESSDATA": "line\nbreak", "buvid3": "unit-fingerprint"})
    assert not bilibili.download_cookie_snapshot({"SESSDATA": "fake; injected=header"})
    assert bilibili.download_cookie_snapshot({**COOKIES, "unsupported": "omit"}) == COOKIES


@pytest.mark.parametrize("failure_source", ["child_error", "process_error", "damaged_json"])
def test_session_is_stdin_only_and_sensitive_subprocess_errors_are_not_exposed(monkeypatch, failure_source):
    stopped = threading.Event()

    def run(args, timeout, *, stop, input_text):
        assert all(COOKIE not in item for item in args)
        assert args[-1] == "--session-stdin" and args[-3:-1] == [VIDEO, "https://proxy.test:7890"]
        assert json.loads(input_text) == COOKIES
        assert timeout == 45 and stop is stopped
        if failure_source == "process_error":
            raise AppError("video_download_failed", COOKIE)
        if failure_source == "damaged_json":
            return "internal output " + COOKIE
        return json.dumps({"error": COOKIE})

    monkeypatch.setattr(process, "run_process", run)
    with pytest.raises(AppError) as caught:
        bilibili.read_parts(VIDEO, stopped, "https://proxy.test:7890", cookies=COOKIES)
    assert caught.value.code == "video_parse_failed"
    assert COOKIE not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None or caught.value.__suppress_context__


def test_authenticated_script_rejects_bad_links_without_any_network():
    with pytest.raises(AppError, match="普通视频链接") as caught:
        bilibili.read_parts("https://www.bilibili.com/not-video", cookies=COOKIES)
    assert caught.value.code == "video_link_invalid"
    assert COOKIE not in str(caught.value)


@pytest.mark.parametrize(("nav", "state", "retained"), [
    ({"code": 0, "data": {"isLogin": True}}, "logged_in", True),
    ({"code": 0, "data": {"isLogin": False}}, "expired", False),
    ({"code": -101}, "expired", False),
    ({"code": 0}, "unknown", True),
    ({"code": 0, "data": {}}, "unknown", True),
    ({"code": 0, "data": ["unexpected"]}, "unknown", True),
    ({"code": 0, "data": {"isLogin": "false"}}, "unknown", True),
    ({"code": 0, "data": {"isLogin": 0}}, "unknown", True),
    ({"code": "0", "data": {"isLogin": True}}, "unknown", True),
    ({"code": -412, "data": {"isLogin": True}}, "unknown", True),
    ([], "unknown", True),
])
def test_nav_requires_boolean_and_preserves_session_when_response_is_ambiguous(tmp_path, monkeypatch, nav, state, retained):
    sessions = bilibili_session.BilibiliSessions(tmp_path)
    sessions.state, sessions._cookies = "logged_in", dict(COOKIES)
    monkeypatch.setattr(bilibili_session.BilibiliClient, "navigation", lambda *args: nav)
    assert sessions.status()["state"] == state
    assert sessions.cookies() == (COOKIES if retained else {})
    assert sessions.download_cookies() == (COOKIES if state == "logged_in" else {})
    exposed = sessions.download_cookies()
    exposed.clear()
    assert bool(sessions.cookies()) is retained


def test_reloaded_session_reuses_cookie_only_after_explicit_nav_verification(tmp_path, monkeypatch):
    private = tmp_path / "_private"
    private.mkdir()
    (private / "bilibili-session.bin").write_bytes(b"unit-stub-ciphertext")
    monkeypatch.setattr(bilibili_session, "persistence_supported", lambda: True)
    monkeypatch.setattr(bilibili_session, "protect", lambda *args, **kwargs: json.dumps(COOKIES).encode())
    monkeypatch.setattr(bilibili_session.BilibiliClient, "navigation", lambda *args: pytest.fail("不重复向 nav 验证"))
    sessions = bilibili_session.BilibiliSessions(tmp_path)
    assert sessions.public()["state"] == "unknown"
    assert COOKIE not in json.dumps(sessions.public())
    assert sessions.cookies() == COOKIES
    assert not sessions.download_cookies()
    monkeypatch.setattr(bilibili_session.BilibiliClient, "navigation",
                        lambda *args: {"code": 0, "data": {"isLogin": True}})
    assert sessions.status()["state"] == "logged_in"
    assert sessions.download_cookies() == COOKIES


def test_late_nav_cannot_restore_expired_session(tmp_path, monkeypatch):
    sessions = bilibili_session.BilibiliSessions(tmp_path)
    sessions.state, sessions._cookies = "logged_in", dict(COOKIES)
    attempts = 0

    def navigation(*args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            assert sessions.status()["state"] == "expired"
            return {"code": 0, "data": {"isLogin": True}}
        return {"code": -101}

    monkeypatch.setattr(bilibili_session.BilibiliClient, "navigation", navigation)
    assert sessions.status()["state"] == "expired"
    assert not sessions.download_cookies()


def test_scan_does_not_publish_cookie_until_nav_confirms_boolean_true(tmp_path, monkeypatch):
    sessions = bilibili_session.BilibiliSessions(tmp_path)
    identifier = "a" * 32
    sessions.current = identifier
    sessions.records[identifier] = {"state": "waiting", "expires": time.monotonic() + 60,
                                   "key": "unit-key", "cookies": dict(COOKIES)}
    responses = iter([{"code": 0, "data": {"isLogin": "true"}}, {"code": 0, "data": {"isLogin": True}}])
    monkeypatch.setattr(bilibili_session, "persistence_supported", lambda: False)
    monkeypatch.setattr(bilibili_session.BilibiliClient, "navigation", lambda *args: next(responses))
    assert sessions.poll(identifier)["state"] == "unknown"
    assert not sessions.download_cookies()
    assert sessions.poll(identifier)["state"] == "success"
    assert sessions.download_cookies() == COOKIES
