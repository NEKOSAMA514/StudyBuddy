from .urls import video_url
from copy import deepcopy
import json
import math
import re
from pathlib import Path
import sys
from urllib.parse import urlsplit, urlunsplit
from yt_dlp import YoutubeDL
from ..errors import AppError
from .process import downloader_args, format_selector, run_process
from .bilibili import is_bilibili, read_parts
from .subtitles import youtube_source
from .bilibili_streams import is_usable_private_format, sanitize_info
from ..util.media_process_errors import stream_failure, write_failure


# 只复用解析得到的公开静态图。签名、凭据和其他站点地址不随资料保存。
def _public_thumbnail(origin, value):
    if not isinstance(value, str):
        return None
    url = value.partition("?")[0].partition("#")[0]
    if origin.get("platform") == "bilibili":
        if re.fullmatch(r"https?://i[0-9]+\.hdslb\.com/bfs/archive/[\w-]+\.(?:jpe?g|png|webp|avif)", url, re.ASCII):
            return url.replace("http://", "https://", 1)
    if origin.get("platform") == "youtube":
        match = re.fullmatch(r"https?://i[0-9]*\.ytimg\.com/vi(?:_webp)?/([\w-]{11})/[\w-]+\.(?:jpg|webp)", url, re.ASCII)
        if match and match[1] == origin.get("video_id"):
            return url.replace("http://", "https://", 1)
    return None


def source_and_thumbnail(task):
    metadata = task.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    origin = metadata.get("source")
    if not isinstance(origin, dict) or not origin:
        url = task.get("url")
        try:
            origin = youtube_source(url) if isinstance(url, str) else None
        except ValueError:
            origin = None
    return origin, _public_thumbnail(origin or {}, metadata.get("thumbnail"))


def quality_option(info, height):
    # 复用下载器自己的选流与容器判断；只处理已有元数据，不再次访问视频链接。
    source = deepcopy(info)
    source.pop("requested_formats", None)
    source.pop("requested_downloads", None)
    with YoutubeDL({"quiet": True, "no_warnings": True, "check_formats": False,
                    "format": format_selector(), "format_sort": [f"res:{height}", "hasaud"], "format_sort_force": True}) as downloader:
        selected = downloader.process_ie_result(source, download=False)
    parts = selected.get("requested_formats") or [next(
        item for item in selected["formats"] if item["format_id"] == selected["format_id"])]
    sizes, approximate = [], len(parts) > 1
    for part in parts:
        size = part.get("filesize")
        if not isinstance(size, (int, float)) or not math.isfinite(size) or size <= 0:
            size = part.get("filesize_approx")
            approximate = True
        if not isinstance(size, (int, float)) or not math.isfinite(size) or size <= 0:
            return {"height": height, "ext": selected.get("ext"), "filesize": None, "approximate": False}
        sizes.append(size)
    return {"height": height, "ext": selected.get("ext"), "filesize": round(sum(sizes)), "approximate": approximate}


def _authenticated_info(url, stop, proxy, cookies, cid):
    worker = Path(__file__).with_name("bilibili_streams.py").resolve()
    payload = json.dumps({"cookies": cookies, "cid": cid})
    raw = run_process([sys.executable, str(worker), url, proxy], 45, stop=stop, input_text=payload,
                      stage="stream_metadata")
    try:
        response = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        raise stream_failure({}, "stream_metadata") from None
    info = response.get("info") if isinstance(response, dict) else None
    if not isinstance(response, dict) or not isinstance(info, dict) or "error" in response:
        raise stream_failure(response if isinstance(response, dict) else {}, "stream_metadata")
    # 只信任上面固定、限制第一方 HTTPS 请求范围的 worker 回传的取流数据。
    return sanitize_info(info, cookies, for_download=True, _scoped_bili_source=True)


# 固定本次代理读取视频元信息、分 P 和画质，保留实际下载可复用的源信息。
def parse_video(url, stop=None, source_path=None, proxy="", *, bilibili_cookies=None, capture_authenticated_info=None):
    url = video_url(url)
    bilibili = is_bilibili(url)
    authenticated = bilibili and bool(bilibili_cookies)
    try:
        parts = None
        if bilibili:
            session = {"cookies": bilibili_cookies} if authenticated else {}
            parts = read_parts(url, stop, proxy, **session)
        if authenticated:
            # 认证流程不能在清单协议异常时退回匿名取流或选择其他分 P。
            if not isinstance(parts, dict) or not isinstance(parts.get("source"), dict):
                raise stream_failure({}, "bilibili_parts")
            parts = sanitize_info(parts, bilibili_cookies)
        if parts:
            url = parts["source"]["url"]
        if authenticated:
            info = _authenticated_info(url, stop, proxy, bilibili_cookies, parts["source"]["cid"])
        else:
            raw = run_process([*downloader_args(proxy, url), "-J", "--", url], 45, stop=stop, stage="stream_metadata")
            try:
                info = json.loads(raw)
            except (ValueError, TypeError, RecursionError):
                raise stream_failure({}, "stream_metadata") from None
    except AppError as error:
        if error.details or error.code in {"download_interrupted", "video_download_timeout", "video_link_invalid"}:
            raise
        raise stream_failure({"reason": "worker_protocol_invalid"}, "stream_metadata") from None
    if not isinstance(info, dict):
        raise stream_failure({"reason": "upstream_invalid_schema"}, "stream_metadata")
    if info.get("_type") in {"playlist", "multi_video"} or "entries" in info:
        raise AppError("video_link_invalid", "本轮仅支持单个视频链接，请选择具体视频。",
                       stage="stream_metadata", reason="unsupported_source")
    if info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming"}:
        raise AppError("video_link_invalid", "暂不支持直播或尚未开始的视频。",
                       stage="stream_metadata", reason="unsupported_source")
    formats = info.get("formats", [])
    if not isinstance(formats, list) or any(not isinstance(item, dict) for item in formats):
        raise stream_failure({"reason": "upstream_invalid_schema"}, "stream_metadata")
    reported_formats = formats
    if authenticated:
        formats = info["formats"] = [item for item in formats if is_usable_private_format(item)]
    heights = sorted({int(item["height"]) for item in formats
                      if isinstance(item.get("height"), (int, float)) and math.isfinite(item["height"])
                      and item["height"] > 0 and item.get("vcodec") not in {None, "none"}
                      and not item.get("has_drm")})
    if not heights:
        # 不把纯音频计入；未知标记、被过滤的普通流或无流都不能证明只有受保护视频。
        video = [item for item in reported_formats if item.get("vcodec") != "none"]
        if video and all(item.get("vcodec") and item.get("has_drm") is True for item in video):
            raise stream_failure({"reason": "drm_protected"}, "stream_metadata")
        raise AppError("video_parse_failed", "没有找到可下载的视频画质，当前链接可能需要登录或暂不受支持。",
                       stage="stream_metadata", reason="no_formats")
    if parts:
        # 下载直接读取此快照，保证文件名、时长和来源均对应已选择的 P。
        info.update(title=parts["title"], duration=parts["parts"][parts["selected_part"] - 1]["duration"])
    if bilibili and not authenticated:
        info = sanitize_info(info)
    if authenticated:
        # 必要的媒体签名只停留在内存；后台会由 stdin 交给匿名下载器。
        if capture_authenticated_info is not None:
            capture_authenticated_info(json.dumps(info, ensure_ascii=False))
    elif source_path is not None:
        payload = json.dumps(info, ensure_ascii=False) if bilibili else raw
        try:
            Path(source_path).write_text(payload, encoding="utf-8")
        except OSError as error:
            raise write_failure(error, "stream_metadata") from None
    duration = info.get("duration")
    duration = duration if isinstance(duration, (int, float)) and math.isfinite(duration) and duration > 0 else None
    thumbnail = info.get("thumbnail")
    if not isinstance(thumbnail, str) or not thumbnail.startswith(("https://", "http://")):
        thumbnail = None
    elif authenticated:
        thumbnail = urlunsplit(urlsplit(thumbnail)._replace(query="", fragment=""))
    try:
        options = [quality_option(info, height) for height in heights]
    except Exception:
        raise stream_failure({"reason": "unexpected"}, "stream_metadata") from None
    return {**({key: parts[key] for key in ("parts", "selected_part", "source")} if parts else {}),
            "url": url, "title": info.get("title") or info.get("id") or "未命名视频",
            "thumbnail": thumbnail, "duration": duration, "qualities": heights,
            "quality_options": options,
            "default_quality": next((height for height in heights if height >= 360), max(heights))}
