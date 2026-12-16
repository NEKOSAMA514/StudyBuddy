"""Synthetic coverage for the exact host's signed, device-bound media."""
from email.message import Message
from http.cookiejar import Cookie
from io import BytesIO
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from requests import Response
from requests.adapters import BaseAdapter
from yt_dlp import YoutubeDL
from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError, RequestError
from yt_dlp.utils import DownloadError

from app.video_download.bilibili_streams import sanitize_info
from app.video_download.partner_device_download import PartnerScope, partner_device_targets, protected_downloader


download = importlib.import_module("app.video_download.download")
HOST = "upos-hz-mirrorakam.akamaized.net"
DEVICE = "synthetic-device/A"
QUERY = "upsig=synthetic%2BA&mid=734857219&buvid=synthetic-device%2FA&tag=a&tag=b&empty="
URL = f"https://{HOST}/synthetic.m4s?{QUERY}"
OTHER = f"https://edge.bilivideo.com/synthetic.m4s?{QUERY}"
COOKIES = {"SESSDATA": "synthetic-session-secret", "bili_jct": "synthetic-csrf-secret",
           "DedeUserID": "734857219", "buvid3": DEVICE}


def fmt(url=URL, **kwargs):
    return {"url": url, "protocol": "https", **kwargs}


def private(info, cookies=COOKIES, **kwargs):
    return sanitize_info(info, cookies, for_download=True, _scoped_bili_source=True, **kwargs)


def test_signed_device_only_in_scoped_direct_format():
    original = {"url": URL, "formats": [fmt(http_headers={"Cookie": COOKIES["SESSDATA"],
                                                           "Authorization": COOKIES["bili_jct"]})]}
    clean = private(original)
    assert clean["url"] == ""
    assert clean["formats"] == [fmt(http_headers={})]
    assert private(json.loads(json.dumps(clean))) == clean
    assert partner_device_targets(clean) == {URL: DEVICE}
    assert sanitize_info(original, COOKIES, for_download=True)["formats"][0]["url"] == ""
    assert partner_device_targets({"url": URL, "requested_formats": [fmt()]}) == {}
    assert private({"requested_formats": [{"formats": [fmt()]}]})["requested_formats"][0]["formats"] == [fmt("")]


@pytest.mark.parametrize("address", [
    f"https://other.akamaized.net/synthetic.m4s?{QUERY}",
    f"https://sub.{HOST}/synthetic.m4s?{QUERY}",
    f"https://{HOST}.invalid/synthetic.m4s?{QUERY}",
    f"https://{HOST}:8443/synthetic.m4s?{QUERY}",
    URL.replace("synthetic-device%2FA", "not-the-scoped-device"),
    URL.replace("buvid=", "Buvid="),
    URL + "&buvid=synthetic-device%2FA",
    URL + "&buvid3=synthetic-device%2FA",
    URL + "&SESSDATA=synthetic-session-secret",
    URL + "&opaque=synthetic-csrf-secret",
    URL + "&Authorization=synthetic",
])
def test_signed_device_does_not_widen_scope_or_secret_rules(address):
    assert private({"formats": [fmt(address)]})["formats"][0]["url"] == ""


def test_signed_device_collision_and_indirect_urls_are_rejected():
    collided = {**COOKIES, "DedeUserID": DEVICE}
    assert private({"formats": [fmt()]}, collided)["formats"][0]["url"] == ""
    rejected = private({"formats": [fmt(protocol="m3u8_native"), fmt(fragments=[{"url": URL}]),
                                     fmt(manifest_url=URL)]})
    assert rejected["formats"][0]["url"] == ""
    assert rejected["formats"][1]["fragments"][0]["url"] == ""
    assert rejected["formats"][2]["manifest_url"] == ""
    assert partner_device_targets(rejected) == {}


@pytest.mark.parametrize("host", ["edge.bilivideo.com", "edge.bilivideo.cn"])
def test_mixed_snapshot_keeps_original_first_party_tracks_under_guard(host):
    video = OTHER.replace("edge.bilivideo.com", host)
    audio = video.replace("synthetic.m4s", "audio.m4s")
    tracks = [fmt(video), fmt(audio)]
    assert not partner_device_targets(private({"formats": tracks}))
    targets = partner_device_targets(private({"formats": [*tracks, fmt()]}))
    assert targets == {URL: DEVICE, video: DEVICE, audio: DEVICE}

    class Base:
        def process_info(self, info):
            return info

    downloader = protected_downloader(Base, PartnerScope(targets))()
    for pair in (tracks, [fmt(), fmt(audio)], [fmt(video), fmt()]):
        assert downloader.process_info({"requested_formats": pair})["requested_formats"] == pair
    with pytest.raises(DownloadError):
        downloader.process_info({"requested_formats": [fmt(video), fmt(audio + "&extra=1")]})


@pytest.mark.parametrize("candidate", [
    fmt(OTHER.replace("edge.bilivideo.com", "edge.bilivideo.com.invalid")),
    fmt(OTHER.replace("synthetic-device%2FA", "different-device")),
    fmt(OTHER.replace("buvid=", "Buvid=")),
    fmt(OTHER + "&buvid=synthetic-device%2FA"),
    fmt(OTHER + "&buvid3=synthetic-device%2FA"),
    fmt(OTHER, fragments=[{"url": OTHER}]),
    fmt(OTHER, protocol="m3u8_native"),
])
def test_mixed_snapshot_rejects_unverified_first_party_tracks(candidate):
    info = {"formats": [fmt(), candidate], "requested_formats": [fmt(OTHER)]}
    targets = partner_device_targets(info)
    assert targets == {URL: DEVICE}
    with pytest.raises(DownloadError):
        PartnerScope(targets).check_format(candidate, DownloadError)


@pytest.mark.parametrize("protected", [False, True])
def test_stdin_selects_guard_only_for_partner_device_snapshot(monkeypatch, tmp_path, protected):
    selected = URL if protected else "https://ordinary.invalid/synthetic.mp4"
    data = json.dumps({"formats": [fmt(selected)]})
    output = tmp_path / "synthetic.mp4"
    called = []

    def run(args, timeout, on_line, stop, *, input_text, stage):
        called.append(args)
        assert input_text == data
        assert args[-2:] == ["--load-info-json", "-"]
        if protected:
            assert Path(args[1]).name == "partner_device_download.py"
            assert "--no-plugin-dirs" in args and "--no-check-formats" in args
        else:
            assert args[1:3] == ["-m", "yt_dlp"]
        assert DEVICE not in str(args) and COOKIES["SESSDATA"] not in str(args)
        on_line("SF_FILE:" + json.dumps(str(output)))

    monkeypatch.setattr(download, "run_process", run)
    monkeypatch.setattr(download, "verify_video", lambda path, *args: Path(path))
    assert download.download_video("https://www.bilibili.com/video/BV1UhpK6RErH", 360, tmp_path,
                                   source_info=data) == output
    assert len(called) == 1


class RedirectAdapter(BaseAdapter):
    def __init__(self, location):
        self.location = location
        self.requests = []

    def send(self, prepared, **kwargs):
        self.requests.append(prepared)
        response = Response()
        response.status_code = 302
        response.reason = "Found"
        response.headers["Location"] = self.location
        response.url = prepared.url
        response.request = prepared
        response.raw = BytesIO(b"")
        message = Message()
        message["Set-Cookie"] = "adapter_cookie=synthetic; Secure; Path=/"
        response.raw._original_response = SimpleNamespace(msg=message)
        return response

    def close(self):
        pass


@pytest.mark.parametrize("location", [OTHER, URL])
def test_requests_adapter_never_sends_redirect_or_cookie(location):
    downloader = protected_downloader(YoutubeDL, PartnerScope({URL: DEVICE}))
    with downloader({"quiet": True, "proxy": ""}, auto_init=False) as yd:
        director = yd._request_director
        handler = director.handlers["Requests"]
        session = handler._get_instance(cookiejar=yd.cookiejar, legacy_ssl_support=None)
        adapter = RedirectAdapter(location)
        session.mount("https://", adapter)
        with pytest.raises(HTTPError) as exc:
            director.send(Request(URL, headers={"Range": "bytes=0-7"}))
        assert exc.value.status == 302
        assert [request.url for request in adapter.requests] == [URL]
        assert adapter.requests[0].headers["Range"] == "bytes=0-7"
        assert "Cookie" not in adapter.requests[0].headers
        assert "Authorization" not in adapter.requests[0].headers
        assert not list(yd.cookiejar)


def test_prepared_transport_never_sends_an_injected_cookie():
    downloader = protected_downloader(YoutubeDL, PartnerScope({URL: DEVICE}))
    with downloader({"quiet": True, "proxy": ""}, auto_init=False) as yd:
        director = yd._request_director
        handler = director.handlers["Requests"]
        session = handler._get_instance(cookiejar=yd.cookiejar, legacy_ssl_support=None)
        adapter = RedirectAdapter(OTHER)
        session.mount("https://", adapter)
        yd.cookiejar.set_cookie(Cookie(0, "test_cookie", "test_value", None, False, HOST, True, False, "/", True,
                                      True, None, True, None, None, {}, False))
        with pytest.raises(RequestError):
            director.send(Request(URL))
        assert [p.url for p in adapter.requests] in ([], [URL])
        assert all("Cookie" not in p.headers for p in adapter.requests)


@pytest.mark.parametrize("outbound", [
    Request(OTHER),
    Request(URL, headers={"Cookie": "test_credential"}),
    Request(URL, headers={"Authorization": "test_credential"}),
    Request(URL, headers={"Host": "unexpected.invalid"}),
    Request(URL, headers={"X-Forwarded-Host": "unexpected.invalid"}),
    Request(URL.replace("%2BA", "%2B%41")),  # altered protected signature
])
def test_guard_rejects_other_egress_before_backend_selection(outbound):
    sentinel = object()  # no handler exists: validation must happen first
    with pytest.raises(RequestError):
        PartnerScope({URL: DEVICE}).send(sentinel, outbound)


def test_guard_rejects_a_prepared_url_reencoded_by_requests():
    raw = URL.replace("%2BA", "%2B%41")
    downloader = protected_downloader(YoutubeDL, PartnerScope({raw: DEVICE}))
    with downloader({"quiet": True, "proxy": ""}, auto_init=False) as yd:
        director = yd._request_director
        handler = director.handlers["Requests"]
        session = handler._get_instance(cookiejar=yd.cookiejar, legacy_ssl_support=None)
        adapter = RedirectAdapter(OTHER)
        session.mount("https://", adapter)
        with pytest.raises(RequestError):
            director.send(Request(raw))
        assert not adapter.requests


def test_protected_job_checks_both_tracks_and_prohibits_network_ffmpeg(monkeypatch):
    class Base:
        params = {"external_downloader": "ffmpeg"}

        def process_info(self, info):
            pytest.fail("Out-of-scope audio must stop the job before downloading video")

        def dl(self, *args):
            pytest.fail("No external downloader may receive the protected address")

    downloader = protected_downloader(Base, PartnerScope({URL: DEVICE}))()
    with pytest.raises(DownloadError):
        downloader.process_info({"requested_formats": [fmt(), fmt(OTHER)]})
    with pytest.raises(DownloadError):
        downloader.dl("synthetic.mp4", fmt())
    with pytest.raises(DownloadError):
        downloader.download(["https://another.invalid"])


def test_unsupported_transport_does_not_fall_back():
    class UnsupportedGuard:
        RH_KEY = "Urllib"

        def validate(self, request):
            pass

        def send(self, request):
            pytest.fail("Never send via a backend whose redirect policy was not installed")

    class Director:
        def _get_handlers(self, request):
            yield UnsupportedGuard()
            pytest.fail("Do not switch backend to avoid a guard rejection")

    with pytest.raises(RequestError):
        PartnerScope({URL: DEVICE}).send(Director(), Request(URL))
