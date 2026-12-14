"""B 站短链只在匿名 HTTPS B23 跳数范围内解析，测试不联网。"""
from contextlib import contextmanager
import io

import pytest
from urllib3._collections import HTTPHeaderDict

from app.video_download import bilibili


SHORT = "https://b23.tv/abc12"
VIDEO = "https://www.bilibili.com/video/BV1UhpK6RErH"


@pytest.fixture
def short_transport(monkeypatch):
    redirects = {}
    requests = []

    class Pool:
        def request(self, method, url, **options):
            requests.append(url)
            assert method == "GET"
            assert options["redirect"] is False and options["retries"] is False
            assert options["preload_content"] is False
            assert not {"cookie", "authorization"} & {key.lower() for key in options["headers"]}
            status, locations = redirects[url]
            response = io.BytesIO(b"")
            response.status = status
            response.headers = HTTPHeaderDict([("Location", value) for value in locations])
            # 即使第一跳得到 Cookie，后续请求也不能使用它。
            response.headers.add("Set-Cookie", "SESSDATA=unit-redirect-cookie")
            return response

    @contextmanager
    def pool(proxy):
        assert proxy == "socks5h://proxy.test:1080"
        yield Pool()

    monkeypatch.setattr(bilibili, "_view_pool", pool)
    return redirects, requests


@pytest.mark.parametrize("entry", [SHORT, "http://b23.tv/abc12", "http://B23.TV:80/abc12", SHORT + "#app"])
def test_entry_may_upgrade_locally_but_does_not_fetch_video_page(short_transport, entry):
    responses, requests = short_transport
    responses[SHORT] = (302, ["next?t=1#ignored"])
    responses["https://b23.tv/next?t=1"] = (307, ["//WWW.BILIBILI.COM:443/video/BV1UhpK6RErH/?p=2&foo=keep#section"])
    resolved = bilibili._resolve_short_link(entry, "socks5h://proxy.test:1080")
    assert resolved == VIDEO + "/?p=2&foo=keep"
    assert requests == [SHORT, "https://b23.tv/next?t=1"]
    assert bilibili.video_identity(resolved) == ("BV1UhpK6RErH", 2)


@pytest.mark.parametrize("entry", [
    "https://b23.tv:8443/abc12",
    "http://b23.tv:8080/abc12",
    "https://alice@b23.tv/abc12",
    "https://b23.tv/extra/abc12",
    "https://b23.tv../abc12",
    "ftp://b23.tv/abc12",
])
def test_invalid_initial_short_link_never_opens_network(short_transport, entry):
    _, requests = short_transport
    with pytest.raises(bilibili.PartsInputError, match="短链接跳转无效"):
        bilibili._resolve_short_link(entry, "socks5h://proxy.test:1080")
    assert requests == []


@pytest.mark.parametrize("location", [
    "http://b23.tv/next",
    "http://www.bilibili.com/video/BV1UhpK6RErH",
    "ftp://b23.tv/next",
    "https://www.bilibili.com.evil.invalid/video/BV1UhpK6RErH",
    "https://b23.tv.evil.invalid/next",
    "//other.invalid/video/BV1UhpK6RErH",
    "https://b23.tv@other.invalid/next",
    "https://unauthorized@b23.tv/next",
    "https://b23.tv:8443/next",
    "https://www.bilibili.com:80/video/BV1UhpK6RErH",
    "https://b23.tv:/next",
    "https://api.bilibili.com/video/BV1UhpK6RErH",
    "https://www.bilibili.com/bangumi/play/ep123",
    "https://www.bilibili.com/video/%42V1UhpK6RErH",
    "https://b23.tv/video/BV1UhpK6RErH",
    "https://b23.tv/next\\@other.invalid",
    "https://b23.tv/ne\nxt",
    "https:/next",
    "///b23.tv/next",
    "",
])
def test_disallowed_hop_is_rejected_before_target_is_requested(short_transport, location):
    responses, requests = short_transport
    responses[SHORT] = (302, [location])
    with pytest.raises(bilibili.PartsInputError, match="短链接跳转无效"):
        bilibili._resolve_short_link(SHORT, "socks5h://proxy.test:1080")
    assert requests == [SHORT]


@pytest.mark.parametrize(("status", "locations"), [
    (302, []),
    (302, ["/first", "/second"]),
    (200, ["/next"]),
])
def test_only_one_location_of_a_redirect_status_is_accepted(short_transport, status, locations):
    responses, requests = short_transport
    responses[SHORT] = (status, locations)
    with pytest.raises(bilibili.PartsInputError):
        bilibili._resolve_short_link(SHORT, "socks5h://proxy.test:1080")
    assert requests == [SHORT]


def test_redirect_loop_canonicalizes_ports_and_fragments(short_transport):
    responses, requests = short_transport
    responses[SHORT] = (302, ["https://www.b23.tv/next"])
    responses["https://www.b23.tv/next"] = (302, ["https://B23.TV:443/abc12#ignored"])
    with pytest.raises(bilibili.PartsInputError):
        bilibili._resolve_short_link(SHORT, "socks5h://proxy.test:1080")
    assert requests == [SHORT, "https://www.b23.tv/next"]


def test_redirect_limit_bounds_requests(short_transport):
    responses, requests = short_transport
    current = SHORT
    for index in range(bilibili.MAX_SHORT_HOPS):
        following = f"https://b23.tv/token{index}"
        responses[current] = (302, [following])
        current = following
    with pytest.raises(bilibili.PartsInputError):
        bilibili._resolve_short_link(SHORT, "socks5h://proxy.test:1080")
    assert len(requests) == bilibili.MAX_SHORT_HOPS and current not in requests

def test_short_link_http_status_is_preserved_without_following_location(short_transport):
    responses, requests = short_transport
    responses[SHORT] = (404, ["https://other.invalid/private"])
    with pytest.raises(bilibili.PartsReadError) as caught:
        bilibili._resolve_short_link(SHORT, "socks5h://proxy.test:1080")
    assert caught.value.status == 404 and requests == [SHORT]
