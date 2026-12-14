"""下载子进程的公开错误映射；仅消费安全的枚举与数字。"""
import re
from ..errors import AppError


_REASON = {
    "invalid_url": ("请检查视频链接。", 400),
    "invalid_part": ("分 P 编号无效，请选择有效的 P。", 400),
    "part_not_found": ("指定的分 P 不存在，请检查链接中的 p 参数。", 400),
    "dns_failed": ("无法解析平台域名，请检查网络。", 502),
    "proxy_failed": ("无法连接已配置的代理，请检查代理设置。", 502),
    "tls_certificate": ("平台证书校验未通过，请检查系统时间与证书。", 502),
    "tls_handshake": ("无法与平台建立安全连接。", 502),
    "transport_failed": ("与视频平台连接失败。", 502),
    "upstream_rejected": ("视频平台拒绝了请求。", 502),
    "upstream_redirected": ("为保护登录凭据，未跟随重定向。", 502),
    "resource_missing": ("视频平台未找到此资源，请检查链接。", 502),
    "rate_limited": ("平台请求过于频繁，请稍后重试。", 503),
    "upstream_5xx": ("视频平台暂不可用，请稍后重试。", 503),
    "provider_rejected": ("视频平台未能完成请求。", 502),
    "upstream_invalid_json": ("平台返回的数据无法读取。", 502),
    "upstream_invalid_schema": ("平台返回的数据结构不完整。", 502),
    "upstream_timeout": ("视频平台响应超时，请稍后重试。", 504),
    "worker_protocol_invalid": ("下载子进程没有返回有效结果。", 500),
    "unexpected": ("处理视频时遇到内部错误，请查看错误报告。", 500),
}


def stream_failure(payload, stage):
    status = payload.get("status", payload.get("upstream_status"))
    status = status if type(status) is int and 300 <= status <= 599 else None
    provider = payload.get("provider_code")
    provider = provider if type(provider) is int and -(2**31) <= provider < 2**31 and provider else None
    reason = payload.get("reason")
    if isinstance(reason, str):
        reason = {"invalid_link": "invalid_url", "dns": "dns_failed", "tls": "tls_handshake",
                  "proxy": "proxy_failed", "connection": "transport_failed", "timeout": "upstream_timeout",
                  "upstream_response": "upstream_invalid_schema", "internal_error": "unexpected"}.get(reason, reason)
    if status is not None:
        reason = ("upstream_redirected" if status < 400 else "resource_missing" if status in {404, 410}
                  else "rate_limited" if status == 429 else "upstream_5xx" if status >= 500 else "upstream_rejected")
    elif provider is not None:
        reason = "provider_rejected"
    elif not isinstance(reason, str) or reason not in _REASON:
        reason = "worker_protocol_invalid"
    message, http = _REASON[reason]
    if status is not None:
        message = f"HTTP {status}：{message}"
    if provider is not None:
        message += f"（平台业务码 {provider}）"
    code = ("video_link_invalid" if http == 400 else "internal_error" if reason == "unexpected"
            else "video_parse_failed")
    return AppError(code, message, http, stage=stage, reason=reason, upstream_status=status,
                    provider_code=provider)


NETWORK_REASONS = {"upstream_http", "dns_failed", "tls_certificate", "tls_handshake", "proxy_failed", "transport_failed", "upstream_timeout"}


def cli_failure(text):
    matched = re.findall(r"\bHTTP(?:\s+Error)?\s*[: ]\s*([345]\d{2})\b", text, re.I)
    if matched:
        return "upstream_http", int(matched[-1])
    for pattern, reason in (
        (r"\bproxy(?:error| connection| tunnel)|tunnel connection failed", "proxy_failed"),
        (r"\bCERTIFICATE_VERIFY_FAILED\b|certificate verify failed", "tls_certificate"),
        (r"\b(?:SSL|TLS)\b", "tls_handshake"),
        (r"name resolution|name or service not known|getaddrinfo|(?:could not|failed to) resolve", "dns_failed"),
        (r"timed? out|timeout", "upstream_timeout"),
        (r"network is unreachable|connection (?:refused|reset|aborted)|failed to connect", "transport_failed"),
    ):
        if re.search(pattern, text, re.I):
            return reason, None
    return "process_failed", None
