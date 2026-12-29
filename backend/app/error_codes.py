"""业务错误分类；请求重试策略保留在调用边界。"""
# 必须有确定的业务原因才可替换通用 422 提示；不接收请求中的自定义文案。
INPUT_PROBLEMS = {
    "profile_missing": ("model_profiles", 404, "这组 API 配置已不存在，请刷新设置。"),
    "profile_active": ("model_profiles", 409, "请先启用另一组配置，再删除当前配置。"),
    "profile_limit": ("model_profiles", 422, "最多保存 50 组 API 配置。"),
    "mark_target_missing": ("note_marks", 400, "重点标记的章节或小标题不存在，请刷新笔记后重新选择。"),
    "parser_unsupported": ("document_import", 400, "目前只有 PDF、PPT 和 PPTX 支持 MinerU 云端解析。"),
}
DOCUMENT_PROBLEMS = {
    "permission_denied": "无法访问文档或保存目录，请检查文件访问权限。",
    "disk_full": "本地磁盘空间不足，请清理空间后重试。",
    "file_missing": "找不到文档所需的文件，请检查原件是否仍在本机。",
    "file_io": "文档读写失败，请检查文件和保存目录。",
}
SUBTITLE_PROBLEMS = {
    "unavailable": "平台没有可用字幕",
    "credentials_missing": "未登录 B 站，平台字幕不可用",
    "credentials_expired": "B 站登录已失效，平台字幕不可用",
    "invalid_response": "平台返回的字幕数据无法读取或不完整",
    "response_too_large": "平台字幕数据过大",
    "wbi_unavailable": "无法读取 B 站字幕所需的校验信息",
    "unreadable": "平台字幕轨道无法读取",
    "provider_rejected": "平台未能提供字幕",
    "upstream_http": "字幕服务未能提供数据",
    "upstream_timeout": "等待平台字幕响应超时",
    "dns_failed": "无法解析字幕服务域名",
    "proxy_failed": "无法连接字幕请求使用的代理",
    "tls_certificate": "字幕服务证书校验失败",
    "tls_handshake": "与字幕服务建立安全连接失败",
    "transport_failed": "无法连接字幕服务",
    "network_failed": "平台字幕网络读取失败",
    "process_timeout": "本机字幕读取程序超时",
    "worker_protocol_invalid": "本机字幕读取程序未返回有效结果",
}


def subtitle_message(reason):
    return SUBTITLE_PROBLEMS.get(reason, "平台字幕读取失败") + "，本次已改用语音识别。"


VALIDATION_ACTIONS = {
    "repair_once": "输出校验未通过，正在修正未完成部分。",
    "discard_extra": "已忽略不属于本次请求的章节。",
}

# 模型错误保留供应商返回的有效原因，未知程序错误使用统一预设摘要。
MODEL_ERRORS = {"model_access_denied", "model_unavailable", "model_request_rejected",
                   "model_response_invalid", "model_stream_error", "model_output_filtered", "model_list_failed"}

KNOWN_ERRORS = {
        "unsupported_extension", "upload_limit", "empty_file", "invalid_length", "invalid_media",
        "duration_limit", "unsupported_codec", "tool_missing", "media_timeout", "frame_missing",
        "model_not_configured", "free_tier_unconfirmed", "model_access_denied", "model_unavailable",
        "model_request_rejected", "model_timeout", "model_output_truncated", "model_incomplete",
        "model_stream_error", "model_response_invalid", "invalid_model_output",
        "unknown_model", "runtime_missing", "model_not_downloaded", "language_unsupported",
        "asr_model_invalid", "model_size_limit", "model_checksum", "invalid_model_path",
        "model_folder_unavailable", "model_delete_failed",
        "download_busy", "model_in_use", "not_found", "not_ready", "wrong_video", "invalid_video",
        "video_in_use", "already_running", "not_stoppable", "not_resumable", "not_retryable",
        "file_missing", "no_evidence", "invalid_evidence", "invalid_timestamp", "local_only",
        "interrupted", "download_interrupted", "settings_load_failed",
        "video_link_invalid", "video_parse_failed", "video_download_failed", "video_download_timeout", "video_output_invalid",
    }
KNOWN_ERRORS.update({"model_input_budget", "processing_failed", "invalid_checkpoint", "media_cancelled", "transcript_save_failed", "checkpoint_cleanup_failed", "generation_changed"})
KNOWN_ERRORS.update({"mineru_token_missing", "mineru_failed", "mineru_download", "mineru_result", "mineru_timeout",
                     "mineru_submission_uncertain", "document_already_prepared"})
KNOWN_ERRORS.update({"document_missing", "document_task_missing", "document_busy", "document_not_prepared",
                     "document_content_missing", "document_source_changed", "document_generation_changed",
                     "document_generation_limit", "document_limit", "document_encoding",
                     "document_dependency", "encrypted_document", "invalid_document", "invalid_document_task_state",
                     "notes_unavailable", "mind_map_generation_failed"})


def model_response_failure(default_code, body, status, message=""):
    """HTTP 状态与供应商标识分开取证，不能从提示文案猜网络原因。"""
    error = body.get("error")
    sources = (body, error) if isinstance(error, dict) else (body,)
    markers = {str(source.get(field, "")).lower() for source in sources for field in ("code", "type")}
    if markers & {"quota_exceeded", "insufficient_quota"}:
        return "model_access_denied", "insufficient_quota"
    if status == 401 or markers & {"401", "invalid_api_key", "invalidapikey", "authentication_error"}:
        return "model_access_denied", "authentication_failed"
    if status == 402 or "402" in markers:
        return "model_access_denied", "payment_required"
    if status == 403 or markers & {"403", "permission_denied", "accessdenied"}:
        return "model_access_denied", "permission_denied"
    if "data_inspection_failed" in markers:
        if any("output data may contain inappropriate content" in str(source.get("message", "")).lower()
               for source in sources):
            return "model_output_filtered", "output_filtered"
        return "model_request_rejected", "request_rejected"
    if markers & {"400", "404", "405", "413", "415", "422", "invalid_request_error",
                  "invalid_parameter", "invalidparameter", "unsupported_parameter", "model_not_found"}:
        return "model_request_rejected", "request_rejected"
    if status is not None and 400 <= status < 500 and status not in {408, 409, 429}:
        return "model_request_rejected", "request_rejected"
    if markers & {"rate_limit_exceeded", "rate_limit_error"} or any(m.startswith("throttling.") for m in markers):
        return "model_unavailable", "rate_limited"
    if status in {None, 429} and any(len(m) == 3 and m.startswith("5") and m.isdecimal() for m in markers):
        return "model_unavailable", "provider_unavailable"
    if status == 429 and message.strip().casefold() == "insufficient balance":
        return "model_access_denied", "insufficient_quota"
    if status == 429 or "429" in markers:
        return "model_unavailable", "rate_limited"
    if status == 408:
        return "model_unavailable", "upstream_timeout"
    if status == 409:
        return "model_unavailable", "upstream_conflict"
    if status is not None and status >= 500:
        return "model_unavailable", "upstream_5xx"
    return default_code, "provider_rejected"


REQUEST_RETRY_ERRORS = frozenset({"model_unavailable", "model_output_filtered", "model_response_invalid",
                                  "model_stream_error", "model_timeout"})
