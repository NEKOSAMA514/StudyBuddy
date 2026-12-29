"""每次错误保存独立的易读日志；密钥和请求输入不写入日志。"""
import json
import errno
import logging
import re
import socket
import ssl
import subprocess
import traceback
import uuid
from datetime import datetime, timedelta, timezone
import httpx
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from typing import Literal
from .errors import AppError, model_error_message
from .error_codes import (DOCUMENT_PROBLEMS, INPUT_PROBLEMS, VALIDATION_ACTIONS, MODEL_ERRORS,
                          KNOWN_ERRORS, subtitle_message)


def error_log_location(reference):
    identifier = f"（错误编号 {reference['error_id']}）" if reference.get("error_id") else ""
    if reference.get("log_saved") is False:
        return f"错误日志未能写入，请检查 log 文件夹权限和磁盘空间{identifier}。"
    if reference.get("log_file"):
        return f"详细日志：{reference['log_file']}{identifier}。"
    return identifier


# 遍历异常原因和异常组并去重，保留真正失败来源以生成统一摘要。
def exception_chain(exc):
    pending, seen = [exc] if exc is not None else [], set()
    while pending:
        cause = pending.pop()
        if id(cause) in seen:
            continue
        seen.add(id(cause))
        yield cause
        if isinstance(cause, BaseExceptionGroup):
            pending.extend(reversed(cause.exceptions))
        following = cause.__cause__ or (cause.__context__ if not cause.__suppress_context__ else None)
        if following is not None:
            pending.append(following)


def certificate_failure(causes):
    return any(isinstance(cause, ssl.SSLCertVerificationError) or
               isinstance(cause, httpx.TransportError) and "CERTIFICATE_VERIFY_FAILED" in str(cause) for cause in causes)


def error_summary(code, message, causes, *, reason=None):
    """优先采用已登记的业务原因；网络异常按类型判断，不匹配供应商文案。"""
    if code in {"delete_cleanup_failed", "document_cleanup_failed"}:
        # 事务已经提交；底层磁盘错误不能覆盖“已删除/已提取”的确认。
        return message
    if code == "invalid_input":
        if reason in INPUT_PROBLEMS:
            return INPUT_PROBLEMS[reason][2]
        return "输入格式错误，请检查填写内容，详情见错误报告。"
    if code == "worker_failed":
        if reason == "claim_read_failed":
            return "无法读取排队任务，未开始本次处理。请检查本地数据库后手动重试。"
        return "后台任务异常中断，已保存的内容仍可使用。请核对进度后手动重试。"
    if code == "subtitle_fetch_failed":
        return subtitle_message(reason)
    if code == "document_import_failed" and reason in DOCUMENT_PROBLEMS:
        return DOCUMENT_PROBLEMS[reason]
    if code == "invalid_document" and reason == "invalid_format":
        # OleFileError 等已确认为格式问题的解析异常也是 OSError 的子类。
        return "文档无法解析，可能已损坏、加密或与扩展名不符。"
    if code == "model_output_validation":
        return VALIDATION_ACTIONS.get(reason, "模型输出的结构或引用校验未通过。")
    # 媒体工具已识别出具体阶段；保留处理方法，不换成底层异常的通用摘要。
    for cause in causes:
        if (isinstance(cause, AppError) and cause.details.get("stage") in {"ffprobe", "ffmpeg"}
                and cause.code in {"tool_missing", "media_timeout", "invalid_media"}):
            return cause.message
    if certificate_failure(causes):
        return "SSL/TLS 证书校验失败，请查看错误报告。"
    if any(isinstance(cause, ssl.SSLError) or
           isinstance(cause, httpx.TransportError) and "[SSL:" in str(cause) for cause in causes):
        return "SSL/TLS 安全连接失败，请查看错误报告。"
    if any(isinstance(cause, (httpx.TimeoutException, TimeoutError, subprocess.TimeoutExpired)) for cause in causes):
        return "请求或处理超时，请查看错误报告。"
    if any(isinstance(cause, (httpx.TransportError, ConnectionError, socket.gaierror)) for cause in causes):
        return "网络连接失败，请查看错误报告。"
    for cause in causes:
        if isinstance(cause, AppError) and cause.code in MODEL_ERRORS:
            return cause.message
    if code in MODEL_ERRORS:
        for cause in causes:
            if isinstance(cause, httpx.HTTPStatusError):
                try:
                    return model_error_message(cause.response.text)
                except httpx.ResponseNotRead:
                    return model_error_message("")
        return message
    for cause in causes:
        if isinstance(cause, httpx.HTTPStatusError):
            status = cause.response.status_code
            if status in {401, 402, 403}:
                return "外部服务拒绝访问，请检查凭据、权限或额度，详情见错误报告。"
            if status == 429:
                return "外部服务请求过于频繁，请稍后重试，详情见错误报告。"
            if status >= 500:
                return "外部服务暂时不可用，请稍后重试，详情见错误报告。"
            return "外部服务拒绝了请求，请查看错误报告。"
    if any(isinstance(cause, PermissionError) for cause in causes):
        return "本地文件访问权限不足，请查看错误报告。"
    if any(isinstance(cause, OSError) and cause.errno == errno.ENOSPC for cause in causes):
        return "本地磁盘空间不足，请查看错误报告。"
    if any(isinstance(cause, FileNotFoundError) for cause in causes):
        return "所需文件或运行工具不存在，请查看错误报告。"
    if any(isinstance(cause, OSError) for cause in causes):
        return "本地文件读写失败，请查看错误报告。"
    if any(isinstance(cause, subprocess.CalledProcessError) for cause in causes):
        return "外部处理程序执行失败，请查看错误报告。"
    if any(isinstance(cause, (ValidationError, RequestValidationError, json.JSONDecodeError)) for cause in causes):
        return "数据格式或校验错误，请查看错误报告。"
    # 这些业务错误已有明确的预设提示，保留操作方法；未知程序异常不推测原因。
    for cause in causes:
        if isinstance(cause, AppError) and cause.code in KNOWN_ERRORS:
            return cause.message
    if code in KNOWN_ERRORS:
        return message
    return {
        "asr_failed": message,
        "ocr_failed": "画面文字识别未能完成。",
        "stopped_operation_failed": "停止前的当前操作未能完成，继续时会重做。",
        "document_generation_failed": "文档笔记生成失败，已保留成功检查点。",
        "document_ocr_failed": "本地 OCR 读取失败，不能据此判断原图是否包含文字。",
        "model_download_failed": "模型下载失败，请在模型设置中重试或查看错误报告。",
        "frontend_error": "页面出现错误，请查看错误报告。",
        "request_network_error": "无法连接本地服务，请检查服务是否运行，详情见错误报告。",
        "response_format_error": "服务返回的数据格式异常，请查看错误报告。",
        "http_error": "请求未能完成，请查看错误报告。",
    }.get(code, "出现了未知错误，请查看错误报告。")


def public_details(context):
    """只发布稳定标识和范围明确的数字；不能直接复制诊断上下文。"""
    details = {key: context[key] for key in ("stage", "reason")
               if isinstance(context.get(key), str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", context[key])}
    for key, lower, upper in (("upstream_status", 100, 599), ("provider_code", -(2**31), 2**31 - 1)):
        if type(context.get(key)) is int and lower <= context[key] <= upper:
            details[key] = context[key]
    return details


class ClientErrorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(max_length=2000)
    stack: str = ""
    location: str = Field(default="", max_length=300)
    code: Literal["frontend_error", "request_network_error", "response_format_error", "http_error"] = "frontend_error"
    request_url: str = Field(default="", max_length=500)
    request_method: str = Field(default="", max_length=10)
    http_status: int | None = Field(default=None, ge=100, le=599)
    response_body: str = ""


class Diagnostics:
    def __init__(self, directory, secret=lambda: ""):
        self.directory = directory
        self.secret = secret

    # 同时清理当前凭据与已知敏感模式，日志和错误文案共用脱敏规则。
    def redact(self, text, secrets=()):
        configured = self.secret()
        configured = (configured,) if isinstance(configured, str) else configured
        for secret in (*configured, *secrets):
            if secret:
                text = text.replace(secret, "[REDACTED]")
        text = re.sub(r"(?i)(\b(?:bearer|basic)\s+)[^\s\"',}]+", r"\1[REDACTED]", text)
        text = re.sub(r"""(?i)((?:token|api[_-]?key|authorization)["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;&}\]]+)""", r"\1[REDACTED]", text)
        return re.sub(r"\b(?:hf_|sk-|ms-)[A-Za-z0-9_-]{8,}", "[REDACTED]", text)

    # 为每次错误生成独立编号和日志引用，写日志失败也返回明确的可读状态。
    def record(self, code, message, exc=None, **context):
        error_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone(timedelta(hours=8)))
        filename = f"{now:%Y-%m-%d_%H-%M-%S}_{error_id}.log"
        stack = context.pop("stack", "")
        # 请求校验的原始上下文和额外字段名可能包含用户输入。
        causes = [exc] if isinstance(exc, RequestValidationError) else list(exception_chain(exc))
        secrets = []
        for cause in causes:
            if isinstance(cause, (httpx.RequestError, httpx.HTTPStatusError)):
                try:
                    authorization = cause.request.headers.get("authorization", "")
                    if authorization:
                        secrets.append(authorization.split(" ", 1)[-1])
                except RuntimeError:
                    pass  # 未绑定请求的测试异常也能生成报告。
        if isinstance(exc, AppError):
            context.update(exc.details)
        if context.get("stage") == "model_download":
            for cause in causes:
                if isinstance(cause, httpx.HTTPStatusError):
                    context.setdefault("upstream_status", cause.response.status_code)
                    context.setdefault("reason", "upstream_http")
                    break
        details = public_details(context)
        signed_source = details.get("stage") in {"document_cloud", "platform_subtitles", "model_download"}
        summary = error_summary(code, message, causes, reason=details.get("reason"))
        if code == "asr_failed" and summary != message:
            # 调用方知道本次是终止还是继续 OCR；两种情况都保留已识别的根因。
            summary = message + summary
        summary = self.redact(summary, secrets)
        reference = {"code": code, "message": summary, "error_id": error_id, **details}
        if summary != message and not signed_source:
            context = {"operation": message, **context}
        def redact_value(value):
            if isinstance(value, str):
                return self.redact(value, secrets)
            if isinstance(value, dict):
                return {key: "[REDACTED]" if re.fullmatch(r"(?i)token|api[_-]?key|authorization", str(key)) else redact_value(item)
                        for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [redact_value(item) for item in value]
            return value
        sections = ["StudyBuddy 错误日志", f"时间：{now:%Y-%m-%d %H:%M:%S}（北京时间 UTC+08:00）",
                    f"错误编号：{error_id}", f"错误代码：{code}", f"简要说明：{summary}",
                    "\n【诊断信息】", json.dumps(redact_value(context), ensure_ascii=False, indent=2, default=str)]
        if exc is not None:
            traces = []
            for cause in causes:
                if signed_source:
                    # 云端、字幕和模型下载地址可能包含临时签名，只记录异常类型和已分类信息。
                    traces.append(type(cause).__name__)
                    continue
                if isinstance(cause, (ValidationError, RequestValidationError)):
                    issues = []
                    for item in cause.errors():
                        issue = {"type": item["type"]}
                        # 启动时保留本地配置的已知字段，HTTP 请求和任意额外字段不记位置或输入。
                        if (code == "settings_load_failed" and isinstance(cause, ValidationError)
                                and item["type"] != "extra_forbidden" and item.get("loc")):
                            issue["field"] = item["loc"][0]
                        issues.append(issue)
                    description = json.dumps(issues, indent=2)
                else:
                    description = str(cause)
                traces.append("".join(traceback.format_tb(cause.__traceback__)) + f"{type(cause).__name__}: {description}\n")
                if isinstance(cause, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
                    for name, value in (("标准输出", cause.stdout), ("标准错误", cause.stderr)):
                        if value:
                            sections.extend([f"\n【外部程序原始{name}】", value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)])
                if isinstance(cause, httpx.HTTPStatusError):
                    response = cause.response
                    try:
                        body = response.text
                    except httpx.ResponseNotRead:
                        body = "响应流未保留正文，请查看异常链中的连接信息。"
                    sections.extend(["\n【HTTP 接口原始报错】", f"HTTP 状态：{response.status_code}",
                                     f"接口地址：{cause.request.url}", "原始响应正文：", body])
            sections.extend(["\n【原始错误与完整异常链】", "\n由以下异常引起（Caused by）：\n".join(traces)])
        if stack:
            sections.extend(["\n【浏览器原始错误与完整堆栈】", stack])
        if exc is None and not stack:
            sections.extend(["\n【原始错误】", "此记录没有异常堆栈，请结合上述诊断信息定位。"])
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with (self.directory / filename).open("x", encoding="utf-8", errors="backslashreplace", newline="\n") as file:
                file.write(self.redact("\n".join(sections), secrets) + "\n")
        except OSError:
            logging.getLogger("studybuddy").error("error_id=%s log_write_failed", error_id)
            return {**reference, "log_saved": False}
        return {**reference, "log_saved": True, "log_file": f"log/{filename}"}

    def close(self):
        # 每次 record 都关闭自己的文件，保留现有服务关闭接口。
        pass
