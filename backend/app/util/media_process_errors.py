"""下载子进程的公开错误映射；仅消费安全的枚举与数字。"""
import errno
import re
from ..errors import AppError


_REASON = {
    "invalid_url": ("请检查视频链接。", 400),
    "unsupported_url": ("暂不支持该链接，请粘贴视频播放页地址。", 400),
    "bot_verification": ("平台要求人机验证，当前请求无法继续。请稍后重试，或上传本地视频。", 502),
    "private_video": ("这是私人视频，需要有访问权限的账号才能观看。", 502),
    "age_restricted": ("该视频有年龄限制，需要通过平台的年龄验证。", 502),
    "members_only": ("该视频仅限会员观看，请确认账号的会员权限。", 502),
    "paid_content": ("该视频需要付费观看，请确认账号的购买权限。", 502),
    "geo_restricted": ("该视频在当前地区不可用。", 502),
    "login_required": ("平台要求登录后才能访问该视频。", 502),
    "video_unavailable": ("该视频暂时不可用，请在原播放页确认视频状态。", 502),
    "drm_protected": ("该视频受 DRM 保护，无法下载。请在原平台观看。", 502),
    "format_unavailable": ("请求的画质不可用，请重新解析链接或选择其他画质。", 502),
    "no_formats": ("没有找到可下载的视频画质，请确认原视频可以正常播放。", 502),
    "js_runtime_missing": ("下载器未找到支持的 JavaScript 运行环境，可能影响画质解析。请检查安装。", 500),
    "extractor_failed": ("下载器未能提取视频信息，请检查下载器更新。", 502),
    "download_incomplete": ("视频数据未下载完整，请重新下载。", 502),
    "write_denied": ("无法写入下载文件，请检查下载目录权限及文件是否被占用。", 500),
    "file_io": ("无法保存下载文件，请检查下载目录后重试。", 500),
    "disk_full": ("磁盘空间不足，请清理空间后重试。", 500),
    "merge_failed": ("音视频合并失败，请检查 FFmpeg 是否正常可用。", 500),
    "probe_failed": ("无法读取下载成品，请检查文件完整性和 FFprobe 安装。", 500),
    "tool_missing": ("未找到所需的媒体处理工具，请检查 FFmpeg 等依赖是否已安装。", 500),
    "process_start_failed": ("无法启动媒体处理程序，请检查安装。", 500),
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


def cli_failure(text, stage="stream_metadata"):
    # 重试时可能先出现其他错误。仅在内存中识别最终错误，不回传下载器原文。
    missing_js = "No supported JavaScript runtime could be found" in text
    errors = re.findall(r"^ERROR:[ \t]*(.*)$", text, re.M)
    if errors:
        text = errors[-1]
    else:
        text = "\n".join(line for line in text.splitlines() if not line.startswith("WARNING:"))
    if re.search(r"no space left on device|not enough space on the disk|\[(?:Errno 28|WinError 112)\]", text, re.I):
        return "disk_full", None
    if stage == "download":
        if re.search(r"\bffmpeg is not installed\b", text, re.I):
            return "tool_missing", None
        if re.search(r"\bunable to write data:\s*\[(?:Errno (?:1|13)|WinError (?:5|32|33))\]", text, re.I):
            return "write_denied", None
        if re.search(r"\bfragment \d+ not found, unable to continue\b|"
                     r"\bcontent too short \(expected \d+ bytes and served \d+\)", text, re.I):
            return "download_incomplete", None
    if stage == "merge":
        return "merge_failed", None
    if stage == "ffprobe":
        return "probe_failed", None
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
        (r"\bhas been rate[- ]limited\b|\bexceeded the rate limit\b", "rate_limited"),
        (r"\brequiring a captcha challenge before playback\b", "bot_verification"),
        (r"confirm (?:that )?you(?:['’]re| are) not a bot", "bot_verification"),
        (r"private video|video is private", "private_video"),
        (r"confirm your age|age[- ]restricted|inappropriate for some users", "age_restricted"),
        (r"members[- ]only|only available (?:for|to) members|join this channel|music premium", "members_only"),
        (r"requires payment|paid video|purchase this video", "paid_content"),
        (r"\bvideo is DRM[- ]protected\b", "drm_protected"),
        (r"\bmay be deleted or geo[- ]restricted\b", "video_unavailable"),
        (r"\bnot available from your location due to geo restriction\b", "geo_restricted"),
        (r"not (?:made this video |currently )?available in your (?:country|region)|geo[- ]restricted", "geo_restricted"),
        (r"\bonly available for registered users\b|\bplease sign in\b", "login_required"),
        (r"(?:log ?in|sign[- ]in|authentication) (?:is )?required|sign in to (?:watch|view|access|continue)", "login_required"),
        (r"unsupported URL:", "unsupported_url"),
        (r"no supported JavaScript runtime|JavaScript runtime (?:is )?required", "js_runtime_missing"),
        (r"requested format is not available", "format_unavailable"),
        (r"no (?:video |playable )?formats (?:found|available)|only images are available", "no_formats"),
        (r"video (?:is )?(?:unavailable|no longer available|has been removed)|this video has been deleted", "video_unavailable"),
        (r"unable to extract\b|signature extraction failed", "extractor_failed"),
    ):
        if re.search(pattern, text, re.I):
            if missing_js and reason in {"no_formats", "format_unavailable"}:
                return "js_runtime_missing", None
            return reason, None
    return "process_failed", None


def process_failure(reason, status, stage):
    if reason == "process_failed":
        message = {"stream_metadata": "视频信息解析失败", "download": "视频下载失败"}.get(stage, "媒体处理失败")
        return AppError("video_download_failed", message + "，请查看错误报告。", 500,
                        stage=stage, reason=reason)
    error = stream_failure({"reason": reason, "status": status}, stage)
    if stage in {"download", "merge", "ffprobe", "task_state", "finalize"}:
        return AppError("video_download_failed", error.message, error.status, **error.details)
    return error


def write_failure(exc, stage):
    winerror = getattr(exc, "winerror", None)
    reason = ("disk_full" if exc.errno == errno.ENOSPC or winerror in {39, 112}
              else "write_denied" if isinstance(exc, PermissionError) or winerror in {5, 32, 33}
              else "file_io")
    return process_failure(reason, None, stage)
