from unittest.mock import AsyncMock
from .fakes import no_delay
from .fakes import run_model
import errno
import json
import ssl
import subprocess
from contextlib import asynccontextmanager

import httpx
import pytest

from app.config import Settings
from app.diagnostics import Diagnostics
from app.errors import AppError
from app.videos.model import ModelClient


def log_text(directory, reference):
    return (directory / reference["log_file"].split("/")[-1]).read_text(encoding="utf-8")


@pytest.mark.parametrize("cause,expected", [
    (httpx.ConnectError("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred"), "SSL/TLS"),
    (ssl.SSLCertVerificationError("certificate verify failed"), "证书校验失败"),
    (httpx.ReadTimeout("timed out"), "超时"),
    (PermissionError(errno.EACCES, "permission denied"), "权限"),
    (OSError(errno.ENOSPC, "no space left"), "空间不足"),
    (FileNotFoundError("missing"), "不存在"),
    (json.JSONDecodeError("invalid JSON", "", 0), "数据格式"),
    (subprocess.TimeoutExpired(["ffmpeg"], 30, stderr=b"decoder stalled"), "超时"),
])
def test_report_summary_names_actual_cause(tmp_path, cause, expected):
    try:
        raise RuntimeError("outer operation failed") from cause
    except RuntimeError as exc:
        reference = Diagnostics(tmp_path).record("processing_failed", "处理失败。", exc)
    assert expected in reference["message"]
    text = log_text(tmp_path, reference)
    assert f"简要说明：{reference['message']}" in text
    assert type(cause).__name__ in text
    if isinstance(cause, subprocess.TimeoutExpired):
        assert "decoder stalled" in text


def test_grouped_error_keeps_cause_and_business_message(tmp_path):
    cause = ExceptionGroup("request failed", [AppError("model_not_downloaded", "请先下载模型文件。")])
    reference = Diagnostics(tmp_path).record("asr_failed", "语音识别失败。", cause)
    assert "请先下载模型文件" in reference["message"]
    assert "AppError" in log_text(tmp_path, reference)


def test_unknown_error_keeps_untrusted_details_only_in_log(tmp_path):
    reference = Diagnostics(tmp_path).record("unrecognized_code", "不可靠的原因推测。", RuntimeError("actual detail"))
    message = reference["message"]
    assert message.strip() and "actual detail" not in message and "不可靠的原因推测" not in message
    detail = log_text(tmp_path, reference)
    assert "actual detail" in detail and "不可靠的原因推测" in detail


@pytest.mark.parametrize("path", [
    "/api/v1/documents/missing/extraction",
    "/api/v1/documents/missing/content",
])
def test_document_missing_returns_404_with_matching_log(client, app, path):
    response = client.get(path)
    assert response.status_code == 404
    reference = response.json()["error"]
    assert reference["code"] == "document_missing"
    message, error_id = reference["message"], reference["error_id"]
    assert isinstance(message, str) and message.strip()
    assert isinstance(error_id, str) and error_id.strip()
    assert reference["log_saved"] is True
    lines = log_text(app.state.pipeline.get_settings().log_dir, reference).splitlines()
    assert f"简要说明：{message}" in lines
    assert f"错误编号：{error_id}" in lines


@pytest.mark.parametrize("status,expected", [(401, "拒绝访问"), (403, "拒绝访问"), (429, "过于频繁"),
                                          (503, "暂时不可用"), (400, "拒绝了请求")])
def test_http_summary_and_full_response(tmp_path, status, expected):
    request = httpx.Request("POST", "https://test.invalid")
    response = httpx.Response(status, text="provider failure detail", request=request)
    cause = httpx.HTTPStatusError("request failed", request=request, response=response)
    reference = Diagnostics(tmp_path).record("model_failed", "模型失败。", cause)
    assert expected in reference["message"]
    assert "provider failure detail" in log_text(tmp_path, reference)
    assert f"HTTP 状态：{status}" in log_text(tmp_path, reference)


def test_user_input_cannot_spoof_ssl_category(client):
    response = client.put("/api/v1/settings/model", json={"base_url": "[SSL: CERTIFICATE_VERIFY_FAILED]"})
    assert response.status_code == 422
    assert "输入格式错误" in response.json()["error"]["message"]


def test_unsaved_token_and_quoted_credentials_are_redacted(tmp_path):
    secret = "unsaved-candidate-credential"
    request = httpx.Request("POST", "https://test.invalid", headers={"Authorization": f"Bearer {secret}"})
    response = httpx.Response(403, text=f"credential received: {secret}", request=request)
    cause = httpx.HTTPStatusError("forbidden", request=request, response=response)
    reference = Diagnostics(tmp_path).record("model_access_denied", "模型拒绝访问。", cause,
        extra='{"token": "two secret words", "authorization": "Basic dXNlcjpwYXNz"}')
    text = log_text(tmp_path, reference)
    assert secret not in text
    assert "two secret words" not in text
    assert "dXNlcjpwYXNz" not in text
    assert "HTTP 状态：403" in text


def test_log_directory_failure_returns_reference_without_hiding_original_error(tmp_path):
    directory = tmp_path / "not-a-directory"
    directory.write_text("occupied", encoding="utf-8")
    reference = Diagnostics(directory).record("failed", "原始操作失败。", RuntimeError("original"))
    assert reference["log_saved"] is False
    assert reference["error_id"].strip() and reference["message"].strip()
    assert "log_file" not in reference


def test_invalid_unicode_does_not_break_error_reporting(tmp_path):
    reference = Diagnostics(tmp_path).record("frontend_error", "bad unicode \ud800")
    assert reference["log_saved"] is True
    assert "bad unicode" in log_text(tmp_path, reference)


def test_early_api_error_has_matching_request_id(client, app):
    response = client.post("/api/v1/videos", headers={"content-length": "invalid"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_length"
    error = response.json()["error"]
    assert response.headers["x-request-id"] in log_text(app.state.pipeline.get_settings().log_dir, error)
    assert f"简要说明：{error['message']}" in log_text(app.state.pipeline.get_settings().log_dir, error)


def test_validation_message_uses_input_category(client, app):
    response = client.patch("/api/v1/videos/missing", json={"filename": ""})
    assert response.status_code == 422
    error = response.json()["error"]
    assert "输入格式错误" in error["message"]
    assert "API 地址" not in error["message"]


def test_browser_response_detail_is_logged_but_not_used_as_summary(client, app):
    response = client.post("/api/v1/diagnostics/client-errors", json={
        "code": "http_error", "message": "untrusted explanation", "stack": "SyntaxError at requestJSON",
        "request_url": "/api/v1/probe", "request_method": "GET", "http_status": 502,
        "response_body": '{"error": "proxy failure", "token": "private candidate"}',
    })
    assert response.status_code == 201
    reference = response.json()
    assert reference["message"] == "请求未能完成，请查看错误报告。"
    text = log_text(app.state.pipeline.get_settings().log_dir, reference)
    assert "proxy failure" in text
    assert "private candidate" not in text
    assert "502" in text


def test_connection_failure_is_not_reported_as_timeout(monkeypatch, tmp_path):
    async def fail(*args, **kwargs):
        raise httpx.ConnectError("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred")
    monkeypatch.setattr(httpx.AsyncClient, "post", fail)
    monkeypatch.setattr("app.analysis.llm.asyncio.sleep", no_delay)
    model = ModelClient(Settings(llm_key="fake-only", free_tier_confirmed=True, llm_stream=False))
    model.diagnostics = Diagnostics(tmp_path)
    with pytest.raises(AppError) as caught:
        run_model(model, "request", [], max_tokens=1024)
    assert caught.value.code != "model_timeout"
    logs = [path.read_text(encoding="utf-8") for path in tmp_path.glob("*.log")]
    assert len(logs) == 2  # 两次待重试失败；最终失败由 API/任务边界记录。
    assert all("SSL/TLS" in text.split("【诊断信息】")[0] for text in logs)


@pytest.mark.parametrize("streaming", [True, False])
def test_provider_error_keeps_original_response(monkeypatch, tmp_path, streaming):
    body = {"error": {"code": "quota_exceeded", "message": "quota depleted"}}
    @asynccontextmanager
    async def stream(*args, **kwargs):
        yield httpx.Response(200, text="data: " + json.dumps(body) + "\n")
    monkeypatch.setattr(httpx.AsyncClient, "stream", stream)
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=httpx.Response(200, json=body)))
    model = ModelClient(Settings(llm_key="fake-only", free_tier_confirmed=True, llm_stream=streaming))
    with pytest.raises(AppError) as caught:
        run_model(model, "request", [], max_tokens=1024)
    reference = Diagnostics(tmp_path).record(caught.value.code, caught.value.message, caught.value)
    text = log_text(tmp_path, reference)
    assert "quota_exceeded" in text
    assert "quota depleted" in text


def test_corrupt_download_state_keeps_parse_error(app):
    from app.recognition.local_models import ModelDownloads
    path = app.state.downloads.directory / "whisper-base.json"
    path.write_text("{broken", encoding="utf-8")
    ModelDownloads(app.state.pipeline.get_settings(), app.state.diagnostics)
    logs = list(app.state.pipeline.get_settings().log_dir.glob("*.log"))
    assert len(logs) == 1
    assert "JSONDecodeError" in logs[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("identifier,status,reason,advice", [
    ("default", 409, "profile_active", "先启用另一组配置"),
    ("missing", 404, "profile_missing", "刷新设置"),
])
def test_profile_conflict_is_not_a_schema_failure(client, app, identifier, status, reason, advice):
    response = client.delete(f"/api/v1/settings/model/profiles/{identifier}")
    assert response.status_code == status
    error = response.json()["error"]
    assert (error["code"], error["stage"], error["reason"]) == ("invalid_input", "model_profiles", reason)
    assert advice in error["message"]
    text = log_text(app.state.pipeline.get_settings().log_dir, error)
    assert f"简要说明：{error['message']}" in text and error["error_id"] in text


def test_profile_limit_and_invalid_request_are_distinct_422s(client, app, monkeypatch):
    from app.settings import model_profiles
    monkeypatch.setattr(model_profiles, "profiles", lambda settings: ({},) * 50)
    url = "/api/v1/settings/model/profiles"
    response = client.post(url, json={"name": "API", "model": "example"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["reason"] == "profile_limit" and "50 组" in error["message"]
    invalid = client.post(url, json={"name": ["private-input"], "extra-private-key": "private-value"})
    assert invalid.status_code == 422
    error = invalid.json()["error"]
    assert "reason" not in error and "输入格式错误" in error["message"]
    text = invalid.text + log_text(app.state.pipeline.get_settings().log_dir, error)
    assert not any(value in text for value in ("private-input", "extra-private-key", "private-value"))


def test_model_download_fallback_message_does_not_echo_unknown_errors(tmp_path):
    error = Diagnostics(tmp_path).record("model_download_failed", "untrusted", RuntimeError("private"),
                                         stage="model_download")
    assert error["stage"] == "model_download" and "模型下载失败" in error["message"]
    assert "private" not in error["message"] and "untrusted" not in error["message"]


@pytest.mark.parametrize("repair,reason,action", [(True, "repair_once", "正在修正"), (False, "discard_extra", "已忽略")])
def test_validation_warning_reports_the_actual_action(tmp_path, repair, reason, action):
    model = ModelClient(Settings())
    model.diagnostics = Diagnostics(tmp_path)
    events = []
    model.activity = lambda state, **details: events.append((state, details))
    model.validation_diagnostic("chapters", {}, ValueError("invalid chapter"), repair=repair)
    [(state, event)] = events
    error = event["error"]
    assert state == ("repair" if repair else "validating")
    assert error["reason"] == reason and error["stage"] == "chapters"
    assert event["message"] == error["message"] and action in event["message"]
    text = log_text(tmp_path, error)
    assert f"简要说明：{error['message']}" in text
    if not repair:
        assert "修正" not in error["message"] and model.calls == 0


@pytest.mark.parametrize("operation", ["overview", "chapters"])
def test_over_budget_repair_reports_no_extra_model_request(monkeypatch, tmp_path, operation):
    from .fakes import model_validator
    model = ModelClient(Settings())
    model.diagnostics = Diagnostics(tmp_path)
    events = []
    model.activity = lambda state, **details: events.append(state)
    monkeypatch.setattr(model, "messages", lambda *args: [{"role": "system", "content": "x"}])
    monkeypatch.setattr(model, "input_limit", lambda *args: 1)
    request = AsyncMock(return_value="{}")
    monkeypatch.setattr(model, "stage_request", request)
    payload = {"chapters": [{"chapter_id": "C1"}]} if operation == "chapters" else {}
    with pytest.raises(AppError) as caught:
        run_model(model, "generate_stage", operation, payload, model_validator(operation, lambda _: None))
    assert caught.value.code == "model_input_budget"
    assert request.await_count == 1 and "repair" not in events
    assert not list(tmp_path.glob("*.log"))


def test_signed_model_download_error_preserves_status_not_redirect_data(tmp_path):
    request = httpx.Request("GET", "https://example.invalid/model?sig=test-private")
    response = httpx.Response(503, text="test-private-body", request=request)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        response.raise_for_status()
    error = Diagnostics(tmp_path).record("model_download_failed", "模型文件下载失败。", caught.value,
                                         stage="model_download")
    text = log_text(tmp_path, error)
    assert error["reason"] == "upstream_http" and error["upstream_status"] == 503
    assert "HTTPStatusError" in text and error["message"] in text
    assert "test-private" not in text + str(error) and "example.invalid" not in text
