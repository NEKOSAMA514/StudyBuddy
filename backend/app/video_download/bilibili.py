"""读取 B 站分 P 清单；网络请求在可取消的下载子进程内执行。"""
import json
import math
from pathlib import Path
import re
import ssl
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

if __package__:
    from .bilibili_client import COOKIE_NAMES, MAX_BYTES
else:
    from bilibili_client import COOKIE_NAMES, MAX_BYTES

VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
# RFC 6265 Cookie 值不含空白、分隔符和控制字符。不接受调用方提供自定义 Cookie 名称。
COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,4096}")
LINK_INVALID = "请使用 B 站普通视频链接。"
PART_INVALID = "分 P 编号无效，请选择有效的 P。"
PART_NOT_FOUND = "指定的分 P 不存在，请检查链接中的 p 参数。"
PARTS_FAILED = "无法读取 B 站分 P 清单，请重新解析链接。"
INPUT_ERRORS = {LINK_INVALID, PART_INVALID, PART_NOT_FOUND}


class PartsInputError(ValueError):
    """本地链接格式或目标 P 无效；只携带预设文案。"""


def download_cookie_snapshot(cookies):
    if not isinstance(cookies, dict):
        return {}
    selected = {name: value for name in COOKIE_NAMES
                if isinstance(value := cookies.get(name), str) and COOKIE_VALUE.fullmatch(value)}
    return selected if "SESSDATA" in selected else {}


def is_bilibili(url):
    return (urlsplit(url).hostname or "").lower() in {
        "bilibili.com", "www.bilibili.com", "m.bilibili.com", "b23.tv", "www.b23.tv"}


def video_identity(url):
    parsed = urlsplit(url)
    match = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10}|av[0-9]+)/?", parsed.path)
    if not is_bilibili(url) or not match:
        raise PartsInputError(LINK_INVALID)
    values = parse_qs(parsed.query, keep_blank_values=True).get("p", ["1"])
    if len(values) != 1 or not re.fullmatch(r"[1-9][0-9]*", values[0]):
        raise PartsInputError(PART_INVALID)
    try:
        page = int(values[0])
    except ValueError:
        raise PartsInputError(PART_INVALID) from None
    return match[1], page


def parts_from_info(info, page):
    if not isinstance(info, dict):
        raise ValueError(PARTS_FAILED)
    bvid = info.get("bvid")
    pages = info.get("pages")
    if not isinstance(bvid, str) or not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid) or not isinstance(pages, list) or not pages:
        raise ValueError(PARTS_FAILED)
    parts = []
    for item in pages:
        if not isinstance(item, dict):
            raise ValueError("分 P 清单不完整，请重新解析链接。")
        number, cid, duration = item.get("page"), item.get("cid"), item.get("duration")
        if (type(number) is not int or number != len(parts) + 1 or type(cid) is not int or cid <= 0
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0):
            raise ValueError("分 P 清单不完整，请重新解析链接。")
        part_title = item.get("part")
        parts.append({"page": number, "cid": cid, "title": part_title if isinstance(part_title, str) and part_title else f"P{number}",
                      "duration": duration, "url": f"https://www.bilibili.com/video/{bvid}?p={number}"})
    if page > len(parts):
        raise PartsInputError(PART_NOT_FOUND)
    selected = parts[page - 1]
    title = info.get("title")
    title = title if isinstance(title, str) and title else bvid
    if len(parts) > 1:
        title = f'P{page} {selected["title"]} · {title}'
    return {"parts": parts, "selected_part": page, "title": title,
            "source": {"platform": "bilibili", "video_id": bvid, "page": page,
                       "cid": selected["cid"], "url": selected["url"]}}


def _view_pool(proxy):
    from urllib3 import PoolManager, ProxyManager
    from yt_dlp.networking._helper import ssl_load_certs

    # 不启用 TLS 密钥日志，使用现有的受信 CA 校验。
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ssl_load_certs(context)
    if not proxy:
        return PoolManager(ssl_context=context)
    if urlsplit(proxy).scheme in {"socks5", "socks5h"}:
        # 使用项目锁定版本已有的 SOCKS 支持，保留本地/代理 DNS 的区别。
        from yt_dlp.networking._requests import SocksProxyManager
        return SocksProxyManager(proxy, ssl_context=context)
    return ProxyManager(proxy, ssl_context=context, proxy_ssl_context=context,
                        use_forwarding_for_https=False)


def _authenticated_view(query, proxy, headers, cookies):
    from urllib3.util import Timeout

    cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items())
    # yt-dlp 的通用请求可自动跟随跳转。已登录请求只发送给固定 HTTPS 接口，禁止跳转。
    with _view_pool(proxy) as pool:
        with pool.request("GET", f"{VIEW_URL}?{urlencode(query)}",
                          headers={**headers, "Cookie": cookie_header},
                          redirect=False, retries=False, preload_content=False,
                          timeout=Timeout(connect=10, read=10)) as response:
            if response.status != 200:
                raise ValueError(PARTS_FAILED)
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError(PARTS_FAILED)
            return json.loads(raw)


def _read(url, proxy, *, cookies=None):
    from yt_dlp import YoutubeDL
    from yt_dlp.networking import Request

    options = {"proxy": proxy, "socket_timeout": 10, "cachedir": False, "quiet": True, "no_warnings": True}
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"}
    if (urlsplit(url).hostname or "").lower() in {"b23.tv", "www.b23.tv"}:
        # 短链只用独立的匿名请求；解析后的 URL 只用来确定 BV/av 和 P。
        with YoutubeDL(options) as downloader:
            with downloader.urlopen(Request(url, headers=headers)) as response:
                url = response.url
    identifier, page = video_identity(url)
    query = {"bvid": identifier} if identifier.startswith("BV") else {"aid": identifier[2:]}
    credentials = download_cookie_snapshot(cookies)
    if credentials:
        result = _authenticated_view(query, proxy, headers, credentials)
    else:
        with YoutubeDL(options) as downloader:
            with downloader.urlopen(Request(f"{VIEW_URL}?{urlencode(query)}", headers=headers)) as response:
                result = json.load(response)
    if not isinstance(result, dict) or type(result.get("code")) is not int or result["code"] != 0:
        raise ValueError(PARTS_FAILED)
    return parts_from_info(result.get("data"), page)


# 启用会话时只通过 stdin 发送本次快照，不暴露到参数、环境、Cookie 文件或任务快照。
def read_parts(url, stop=None, proxy="", *, cookies=None):
    from ..errors import AppError
    from .process import run_process

    args = [sys.executable, str(Path(__file__).resolve()), url, proxy]
    credentials = download_cookie_snapshot(cookies)
    if credentials:
        try:
            raw = run_process([*args, "--session-stdin"], 45, stop=stop, input_text=json.dumps(credentials))
        except AppError as exc:
            if exc.code in {"download_interrupted", "video_download_timeout"}:
                raise
            # run_process 的一般错误可携带子进程文本，已登录请求不将它带到外部。
            raise AppError("video_parse_failed", PARTS_FAILED) from None
    else:
        raw = run_process(args, 45, stop=stop)
    try:
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError(PARTS_FAILED)
    except (ValueError, TypeError) as exc:
        if credentials:
            raise AppError("video_parse_failed", PARTS_FAILED) from None
        raise AppError("video_parse_failed", PARTS_FAILED) from exc
    if "error" in result:
        error = result["error"]
        if isinstance(error, str) and error != PARTS_FAILED and (not credentials or error in INPUT_ERRORS):
            raise AppError("video_link_invalid", error)
        raise AppError("video_parse_failed", PARTS_FAILED)
    return result


if __name__ == "__main__":
    try:
        if len(sys.argv) == 4 and sys.argv[3] == "--session-stdin":
            credentials = download_cookie_snapshot(json.load(sys.stdin))
            if not credentials:
                raise ValueError(PARTS_FAILED)
            result = _read(sys.argv[1], sys.argv[2], cookies=credentials)
        else:
            result = _read(*sys.argv[1:])
    except PartsInputError as exc:
        result = {"error": str(exc)}
    except Exception:
        # 不输出原始异常、响应正文、URL、请求头或凭据，即使错误看起来像 ValueError。
        result = {"error": PARTS_FAILED}
    print(json.dumps(result, ensure_ascii=False))
