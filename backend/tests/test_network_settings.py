import importlib
import json
import os
import sys
import threading
from dataclasses import replace
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.config import Settings
from app.diagnostics import Diagnostics
from app.errors import AppError
from app.main import create_app
from app.settings.network_settings import NetworkSettingsInput, load_network_settings, effective_proxy
from app.video_download.process import downloader_args, network_error_hint, run_process
from app.video_download.tasks import VideoDownloads


def test_save_disable_and_restart(client, app):
    route = "/api/v1/settings/network"
    assert client.get(route).json() == {"enabled": False, "url": ""}
    value = {"enabled": True, "url": "socks5h://host.docker.internal:7890"}
    assert client.put(route, json=value).json() == value
    assert effective_proxy(app.state.video_downloads.get_settings()) == value["url"]
    value["enabled"] = False
    assert client.put(route, json=value).json() == value
    assert effective_proxy(app.state.video_downloads.get_settings()) == ""
    settings = app.state.pipeline.get_settings()
    path = settings.data_dir / "_private/network-settings.json"
    assert json.loads(path.read_text()) == value
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
    with TestClient(create_app(replace(settings, video_proxy_url=""), start_worker=False)) as restarted:
        assert restarted.get(route).json() == value
    assert not path.with_suffix(".tmp").exists()


@pytest.mark.parametrize("url", ["http://localhost:7890", "https://127.0.0.1:443", "socks5://[::1]:1080", "socks5h://proxy.local:1080"])
def test_supported_address(url):
    assert NetworkSettingsInput(enabled=True, url=url).url == url


@pytest.mark.parametrize("url", ["", "ftp://localhost:21", "localhost:7890", "http://", "http://user:pass@host:7890",
    "http://user@host:7890", "http://host:0", "http://host:65536", "http://host:abc", "socks5://:1080",
    "http://host:7890/path", "http://host:7890?x=y", "http://host:7890#x", "http://ho st:7890", "http://host:\n7890"])
def test_invalid_address_rejected(url):
    with pytest.raises(ValidationError):
        NetworkSettingsInput(enabled=True, url=url)


def test_save_failure_keeps_current_settings(client, app, monkeypatch):
    def fail(_):
        raise OSError("test disk failure")
    monkeypatch.setattr("app.settings.settings_service.save_network_settings", fail)
    response = client.put("/api/v1/settings/network", json={"enabled": True, "url": "http://localhost:7890"})
    assert response.status_code == 500
    assert client.get("/api/v1/settings/network").json() == {"enabled": False, "url": ""}
    assert effective_proxy(app.state.video_downloads.get_settings()) == ""


def test_private_route_rejects_external_origin(client):
    response = client.put("/api/v1/settings/network", headers={"Origin": "https://example.com"}, json={"enabled": False, "url": ""})
    assert response.status_code == 403


def test_no_saved_config_is_direct(tmp_path):
    assert effective_proxy(load_network_settings(Settings(data_dir=tmp_path))) == ""
    assert downloader_args()[downloader_args().index("--proxy") + 1] == ""


@pytest.mark.parametrize("url", ["https://www.bilibili.com/video/test", "https://www.youtube.com/watch?v=test", "https://www.tiktok.com/@test/video/1"])
def test_parse_uses_current_proxy_for_every_platform(url, client, monkeypatch):
    calls = []
    def parse(url, stop, source_path, proxy):
        calls.append(proxy)
        return {"url": url}
    monkeypatch.setattr("app.video_download.tasks.parse_video", parse)
    route = "/api/v1/video-downloads/parse"
    assert client.post(route, json={"url": url}).status_code == 200
    assert client.put("/api/v1/settings/network", json={"enabled": True, "url": "http://localhost:7890"}).status_code == 200
    assert client.post(route, json={"url": url}).status_code == 200
    assert calls == ["", "http://localhost:7890"]


def test_child_environment_isolated(monkeypatch):
    keys = ["HTTP_PROXY", "https_proxy", "All_Proxy", "NO_PROXY", "ftp_proxy"]
    for key in keys:
        monkeypatch.setenv(key, "test-value")
    output = run_process([sys.executable, "-c", "import os,json; print(json.dumps(dict(os.environ)))"], 10)
    child = json.loads(output)
    assert not any(key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "ftp_proxy"} for key in child)
    assert all(os.environ[key] == "test-value" for key in keys)


def test_task_keeps_start_configuration(tmp_path, monkeypatch):
    tasks = importlib.import_module("app.video_download.tasks")
    entered, release = threading.Event(), threading.Event()
    calls = []
    def parse(url, stop, source, proxy):
        calls.append(("parse", proxy))
        entered.set()
        assert release.wait(5)
        source.write_text("{}")
        return {"url": url, "title": "test", "quality_options": []}
    def download(url, quality, directory, progress, stop, source, proxy):
        calls.append(("download", proxy))
        path = directory / "test.mp4"
        path.write_bytes(b"test")
        return path
    monkeypatch.setattr(tasks, "parse_video", parse)
    monkeypatch.setattr(tasks, "download_video", download)
    diagnostics = Diagnostics(tmp_path / "logs", lambda: "")
    from app.settings.current import CurrentSettings
    current = CurrentSettings(Settings(video_proxy_enabled=True, video_proxy_url="http://first:7890"))
    manager = VideoDownloads(tmp_path / "downloads", diagnostics, current.read)
    try:
        manager.start("https://example.com/video", 360)
        assert entered.wait(5)
        current.replace(replace(current.read(), video_proxy_url="socks5h://second:1080"))
        release.set()
        manager.thread.join(5)
        assert manager.current["status"] == "succeeded"
        manager.start("https://example.com/video", 360)
        manager.thread.join(5)
        assert calls == [("parse", "http://first:7890"), ("download", "http://first:7890"),
                         ("parse", "socks5h://second:1080"), ("download", "socks5h://second:1080")]
    finally:
        release.set()
        manager.close()
        diagnostics.close()


@pytest.mark.parametrize("host", ["www.bilibili.com", "b23.tv", "www.xiaohongshu.com", "xhslink.com", "www.douyin.com"])
@pytest.mark.parametrize("message", ["HTTP Error 403: Forbidden", "HTTP Error 412: Precondition Failed", "HTTP Error 429: Too Many Requests", "Connection refused"])
def test_domestic_routing_hint_only_with_proxy(host, message):
    error = AppError("video_download_failed", "ERROR: " + message)
    url = "https://" + host + "/video"
    enabled = network_error_hint(url, error, "http://localhost:7890")
    assert enabled.message.startswith(error.message)
    assert "分流规则" in enabled.message
    disabled = network_error_hint(url, error, "")
    assert "分流规则" not in disabled.message
    assert disabled.code == error.code and disabled.status == error.status


@pytest.mark.parametrize("message", ["HTTP Error 404: Not Found", "HTTP Error 410: Gone", "Video has been removed", "Video deleted", "Invalid URL", "Video does not exist"])
def test_missing_resource_has_no_hint(message):
    error = AppError("video_download_failed", "ERROR: " + message)
    assert network_error_hint("https://www.bilibili.com/video/x", error, "http://localhost:7890") is error


@pytest.mark.parametrize("message", ["Connection refused", "Temporary failure in name resolution", "Host not found", "SSL: CERTIFICATE_VERIFY_FAILED", "TLS handshake failed", "Read timed out"])
def test_network_hint_preserves_raw_error(message):
    error = AppError("video_download_failed", "ERROR: " + message)
    for proxy in ("", "http://localhost:7890"):
        result = network_error_hint("https://www.youtube.com/watch?v=x", error, proxy)
        assert result.message == error.message + "\n请检查「设置 → 网络代理」后重试。"


def test_parse_and_download_use_same_proxy_and_keep_structured_error(tmp_path, monkeypatch):
    from app.video_download import parse_video, download_video
    monkeypatch.setattr("app.video_download.metadata.read_parts", lambda *a: None)
    args_seen = []

    def fail(args, *a, **kw):
        args_seen.append(args)
        phase = kw["stage"]
        raise AppError("video_parse_failed", "视频平台拒绝了请求。", 502,
                       stage=phase() if callable(phase) else phase,
                       reason="upstream_rejected", upstream_status=412)

    for module in ("app.video_download.metadata", "app.video_download.download"):
        monkeypatch.setattr(importlib.import_module(module), "run_process", fail)
    for call, stage in (
        (lambda: parse_video("https://www.bilibili.com/video/x", proxy="https://proxy:443"), "stream_metadata"),
        (lambda: download_video("https://www.bilibili.com/video/x", 360, tmp_path, proxy="https://proxy:443"), "download"),
    ):
        with pytest.raises(AppError) as caught:
            call()
        assert caught.value.details == {"stage": stage, "reason": "upstream_rejected", "upstream_status": 412}
    assert all(args[args.index("--proxy") + 1] == "https://proxy:443" for args in args_seen)


@pytest.mark.parametrize("message,reason,status", [
    ("HTTP Error 412: Precondition Failed", "upstream_rejected", 502),
    ("HTTP Error 404: Not Found", "resource_missing", 502),
    ("Connection refused", "transport_failed", 502),
    ("lossless audio conversion failed", "process_failed", 500),
    ("YouTube is requiring a captcha challenge before playback", "bot_verification", 502),
    ("This content isn't available, try again later. The current session has been rate-limited by YouTube for up to an hour.", "rate_limited", 503),
    ("You have exceeded the rate limit. Try again later", "rate_limited", 503),
    ("This video is only available for registered users", "login_required", 502),
    ("Please sign in. Use --cookies for the authentication.", "login_required", 502),
    ("This video is not available from your location due to geo restriction", "geo_restricted", 502),
    ("This video is DRM protected", "drm_protected", 502),
    ("This video may be deleted or geo-restricted. You might want to try a VPN or a proxy server (with --proxy)", "video_unavailable", 502),
    ("[youtube] id: Sign in to confirm you’re not a bot. Use --cookies", "bot_verification", 502),
    ("Unsupported URL: https://example.invalid/", "unsupported_url", 400),
    ("[youtube] id: Requested format is not available", "format_unavailable", 502),
])
def test_api_error_and_report_only_keep_safe_diagnostics(client, app, monkeypatch, message, reason, status):
    import sys
    sentinel = "https://example.invalid/video?w_rid=PRIVATE_FIXTURE"
    script = f"import sys; print({('ERROR: ' + message + ' ' + sentinel)!r}, file=sys.stderr); sys.exit(1)"
    monkeypatch.setattr("app.video_download.metadata.read_parts", lambda *a: None)
    monkeypatch.setattr("app.video_download.metadata.downloader_args", lambda *a: [sys.executable, "-c", script])
    response = client.post("/api/v1/video-downloads/parse", json={"url": "https://www.bilibili.com/video/test"})
    assert response.status_code == status
    error = response.json()["error"]
    assert error["reason"] == reason and error["stage"] == "stream_metadata"
    if message.startswith("HTTP Error"):
        assert error["upstream_status"] == int(message.split()[2].rstrip(":"))
    else:
        assert "upstream_status" not in error
    assert sentinel not in response.text and "分流规则" not in error["message"]
    report = (app.state.pipeline.get_settings().log_dir / error["log_file"].split("/")[-1]).read_text(encoding="utf-8")
    assert sentinel not in report and error["error_id"] in report and reason in report


@pytest.mark.parametrize("message,reason", [
    ("Sign in to confirm you're not a bot", "bot_verification"),
    ("Private video. Sign in if you've been granted access", "private_video"),
    ("Sign in to confirm your age", "age_restricted"),
    ("Join this channel to get access to members-only content", "members_only"),
    ("This video requires payment to watch", "paid_content"),
    ("Video unavailable. The uploader has not made this video available in your country", "geo_restricted"),
    ("Login required. Use --cookies", "login_required"),
    ("Video unavailable", "video_unavailable"),
    ("No video formats found!", "no_formats"),
    ("No supported JavaScript runtime could be found", "js_runtime_missing"),
    ("Unable to extract player response", "extractor_failed"),
    ("HTTP Error 403: Forbidden", "upstream_rejected"),
])
def test_terminal_download_error_wins_over_earlier_warning(message, reason):
    text = f"WARNING: HTTP Error 429\nERROR: [youtube] id: {message} secret_fixture"
    script = f"import sys; print({text!r}, file=sys.stderr); sys.exit(1)"
    with pytest.raises(AppError) as caught:
        run_process([sys.executable, "-c", script], 5, stage="download")
    assert caught.value.code == "video_download_failed"
    assert caught.value.details["reason"] == reason
    assert "secret_fixture" not in caught.value.message


@pytest.mark.parametrize("stage,message,reason", [
    ("merge", "HTTP Error 403: secret_fixture", "merge_failed"),
    ("merge", "No space left on device", "disk_full"),
    ("ffprobe", "Invalid data found when processing input", "probe_failed"),
    ("download", "[WinError 112] secret_fixture", "disk_full"),
    ("download", "You have requested merging of multiple formats but ffmpeg is not installed. Aborting due to --abort-on-error", "tool_missing"),
    ("download", "fragment 7 not found, unable to continue", "download_incomplete"),
    ("download", "content too short (expected 1000 bytes and served 512)", "download_incomplete"),
    ("download", "unable to write data: [Errno 13] Permission denied", "write_denied"),
    ("download", "unable to write data: [WinError 32] file in use", "write_denied"),
])
def test_local_media_diagnostics(stage, message, reason):
    script = f"import sys; print({message!r}, file=sys.stderr); sys.exit(1)"
    with pytest.raises(AppError) as caught:
        run_process([sys.executable, "-c", script], 5, stage=stage)
    assert caught.value.details == {"reason": reason, "stage": stage}
    assert "secret_fixture" not in caught.value.message


@pytest.mark.parametrize(("reason", "http", "public_reason"), [
    ("dns", 502, "dns_failed"), ("tls", 502, "tls_handshake"), ("proxy", 502, "proxy_failed"),
    ("timeout", 504, "upstream_timeout"), ("upstream_response", 502, "upstream_invalid_schema"),
    ("internal_error", 500, "unexpected"),
])
def test_typed_worker_reasons_are_not_exposed_as_link_errors(reason, http, public_reason):
    from app.util.media_process_errors import stream_failure
    error = stream_failure({"reason": reason, "debug": "untrusted fixture"}, "bilibili_parts")
    assert error.status == http and error.code != "video_link_invalid"
    assert error.details == {"stage": "bilibili_parts", "reason": public_reason}
    assert "untrusted fixture" not in error.message


def test_protocol_stdout_is_separate_and_local_timeout_has_its_own_reason():
    import sys
    script = 'import sys; print("a downloader warning", file=sys.stderr); print("{}")'
    assert run_process([sys.executable, "-c", script], 5, stage="bilibili_parts").strip() == "{}"
    with pytest.raises(AppError) as raised:
        run_process([sys.executable, "-c", "import time; time.sleep(5)"], .15, stage="ffprobe")
    assert raised.value.status == 503
    assert raised.value.details == {"stage": "ffprobe", "reason": "process_timeout"}


def test_certificate_error_is_distinct_from_tls_handshake():
    import ssl
    from app.util.media_process_errors import cli_failure
    from app.video_download.failure_details import transport_failure
    assert transport_failure(ssl.SSLCertVerificationError("fixture")) == ("tls_certificate", None)
    assert transport_failure(ssl.SSLError("fixture")) == ("tls_handshake", None)
    assert cli_failure("ERROR: SSL CERTIFICATE_VERIFY_FAILED") == ("tls_certificate", None)


def test_missing_runtime_warning_only_informs_format_failures():
    from app.util.media_process_errors import cli_failure
    warning = "WARNING: [youtube] No supported JavaScript runtime could be found.\n"
    assert "--no-warnings" not in downloader_args(url="https://www.youtube.com/watch?v=test")
    assert "--no-warnings" in downloader_args()
    assert cli_failure(warning) == ("process_failed", None)
    assert cli_failure(warning + "ERROR: No video formats found!") == ("js_runtime_missing", None)
    assert cli_failure(warning + "ERROR: Private video") == ("private_video", None)
    assert cli_failure(warning + "ERROR: unknown") == ("process_failed", None)
