"""读取 B 站分 P 清单；网络请求在可取消的下载子进程内执行。"""
import json
import math
from pathlib import Path
import re
import ssl
import sys
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

if __package__:
    from .bilibili_client import COOKIE_NAMES, MAX_BYTES
    from .failure_details import http_status, transport_failure
else:
    from bilibili_client import COOKIE_NAMES, MAX_BYTES
    from failure_details import http_status, transport_failure

VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
SHORT_HOSTS = frozenset({"b23.tv", "www.b23.tv"})
VIDEO_HOSTS = frozenset({"bilibili.com", "www.bilibili.com", "m.bilibili.com"})
VIDEO_PATH = re.compile(r"/video/(BV[0-9A-Za-z]{10}|av[0-9]+)/?")
SHORT_PATH = re.compile(r"/[0-9A-Za-z_-]{1,64}/?")
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
MAX_SHORT_HOPS = 5
BILIBILI_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"}
# RFC 6265 Cookie 值不含空白、分隔符和控制字符。不接受调用方提供自定义 Cookie 名称。
COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,4096}")
LINK_INVALID = "请使用 B 站普通视频链接。"
PART_INVALID = "分 P 编号无效，请选择有效的 P。"
PART_NOT_FOUND = "指定的分 P 不存在，请检查链接中的 p 参数。"
PARTS_FAILED = "无法读取 B 站分 P 清单，请重新解析链接。"
SHORT_LINK_INVALID = "B 站短链接跳转无效，请使用普通视频链接。"
INPUT_ERRORS = {LINK_INVALID, PART_INVALID, PART_NOT_FOUND, SHORT_LINK_INVALID}


class PartsInputError(ValueError):
    """本地链接格式或目标 P 无效；只携带预设文案。"""


class PartsReadError(ValueError):
    def __init__(self, reason, status=None, provider_code=None):
        self.reason, self.status, self.provider_code = reason, status, provider_code
        super().__init__(PARTS_FAILED)


def download_cookie_snapshot(cookies):
    if not isinstance(cookies, dict):
        return {}
    selected = {name: value for name in COOKIE_NAMES
                if isinstance(value := cookies.get(name), str) and COOKIE_VALUE.fullmatch(value)}
    return selected if "SESSDATA" in selected else {}


def is_bilibili(url):
    return urlsplit(url).hostname in (VIDEO_HOSTS | SHORT_HOSTS)


def video_identity(url):
    parsed = urlsplit(url)
    match = VIDEO_PATH.fullmatch(parsed.path)
    if parsed.hostname not in VIDEO_HOSTS or not match:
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
        raise PartsReadError("upstream_invalid_schema")
    bvid = info.get("bvid")
    pages = info.get("pages")
    if not isinstance(bvid, str) or not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid) or not isinstance(pages, list) or not pages:
        raise PartsReadError("upstream_invalid_schema")
    parts = []
    for item in pages:
        if not isinstance(item, dict):
            raise PartsReadError("upstream_invalid_schema")
        number, cid, duration = item.get("page"), item.get("cid"), item.get("duration")
        if (type(number) is not int or number != len(parts) + 1 or type(cid) is not int or cid <= 0
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0):
            raise PartsReadError("upstream_invalid_schema")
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


def _valid_redirect_text(value):
    return (isinstance(value, str) and 0 < len(value) <= 4096 and "\\" not in value
            and not any(ord(char) <= 32 or ord(char) == 127 for char in value))


def _short_target(url, *, initial=False):
    if not _valid_redirect_text(url):
        raise PartsInputError(SHORT_LINK_INVALID)
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
    except ValueError:
        raise PartsInputError(SHORT_LINK_INVALID) from None
    allowed_hosts = SHORT_HOSTS if initial else SHORT_HOSTS | VIDEO_HOSTS
    port = 80 if initial and parsed.scheme == "http" else 443
    schemes = {"http", "https"} if initial else {"https"}
    path = SHORT_PATH if host in SHORT_HOSTS else VIDEO_PATH
    # 比较整个 authority，拒绝非默认端口、认证信息和有歧义的主机写法。
    if (parsed.scheme not in schemes or host not in allowed_hosts
            or parsed.netloc.lower() not in {host, f"{host}:{port}"} or not path.fullmatch(parsed.path)):
        raise PartsInputError(SHORT_LINK_INVALID)
    # 起始 HTTP 分享只做本地升级；之后绝不跟随 HTTPS 降级，并移除不参与请求的片段。
    return urlunsplit(("https", host, parsed.path, parsed.query, "")), host


def _short_redirect_url(current, location):
    if not _valid_redirect_text(location):
        raise PartsInputError(SHORT_LINK_INVALID)
    try:
        target = urlsplit(location)
        if (target.scheme and (target.scheme != "https" or not target.netloc)
                or location.startswith("//") and not target.netloc):
            raise ValueError()
        return urljoin(current, location)
    except ValueError:
        raise PartsInputError(SHORT_LINK_INVALID) from None


def _resolve_short_link(url, proxy):
    from urllib3.util import Timeout

    current, _ = _short_target(url, initial=True)
    seen = set()
    # 不使用会自动跟随重定向的 yt-dlp 请求器；这个独立连接池不接受会话或 Cookie。
    with _view_pool(proxy) as pool:
        for _ in range(MAX_SHORT_HOPS):
            if current in seen:
                raise PartsInputError(SHORT_LINK_INVALID)
            seen.add(current)
            with pool.request("GET", current, headers=BILIBILI_HEADERS,
                              redirect=False, retries=False, preload_content=False,
                              timeout=Timeout(connect=10, read=10)) as response:
                if response.status not in REDIRECT_STATUSES:
                    if http_status(response.status):
                        raise PartsReadError("upstream_http", response.status)
                    raise PartsInputError(SHORT_LINK_INVALID)
                targets = response.headers.getlist("Location")
                if len(targets) != 1:
                    raise PartsInputError(SHORT_LINK_INVALID)
                target = _short_redirect_url(current, targets[0])
            current, host = _short_target(target)
            if host in VIDEO_HOSTS:
                # 不请求视频页；仅把已校验的 BV/av 与 p 交回现有分 P 流程。
                return current
    raise PartsInputError(SHORT_LINK_INVALID)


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
                raise PartsReadError("upstream_http", http_status(response.status))
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise PartsReadError("upstream_invalid_schema")
            return json.loads(raw)


def _read(url, proxy, *, cookies=None):
    from yt_dlp import YoutubeDL
    from yt_dlp.networking import Request

    options = {"proxy": proxy, "socket_timeout": 10, "cachedir": False, "quiet": True, "no_warnings": True}
    headers = BILIBILI_HEADERS
    if urlsplit(url).hostname in SHORT_HOSTS:
        url = _resolve_short_link(url, proxy)
    identifier, page = video_identity(url)
    query = {"bvid": identifier} if identifier.startswith("BV") else {"aid": identifier[2:]}
    credentials = download_cookie_snapshot(cookies)
    if credentials:
        result = _authenticated_view(query, proxy, headers, credentials)
    else:
        with YoutubeDL(options) as downloader:
            with downloader.urlopen(Request(f"{VIEW_URL}?{urlencode(query)}", headers=headers)) as response:
                result = json.load(response)
    if not isinstance(result, dict) or type(result.get("code")) is not int:
        raise PartsReadError("upstream_invalid_schema")
    if result["code"] != 0:
        raise PartsReadError("provider_rejected", provider_code=result["code"])
    return parts_from_info(result.get("data"), page)


def _validate_parts_result(result):
    parts, source = result.get("parts"), result.get("source")
    selected, title = result.get("selected_part"), result.get("title")
    if (not isinstance(parts, list) or not parts or not isinstance(source, dict)
            or type(selected) is not int or not 1 <= selected <= len(parts)
            or not isinstance(title, str) or not title.strip()):
        raise ValueError()
    bvid = source.get("video_id")
    if (source.get("platform") != "bilibili" or not isinstance(bvid, str)
            or not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid)
            or type(source.get("page")) is not int or source["page"] != selected
            or type(source.get("cid")) is not int):
        raise ValueError()
    for number, item in enumerate(parts, 1):
        if not isinstance(item, dict):
            raise ValueError()
        duration, part_title = item.get("duration"), item.get("title")
        if (type(item.get("page")) is not int or item["page"] != number
                or type(item.get("cid")) is not int or item["cid"] <= 0
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0
                or not isinstance(part_title, str) or not part_title.strip()
                or item.get("url") != f"https://www.bilibili.com/video/{bvid}?p={number}"):
            raise ValueError()
    current = parts[selected - 1]
    if source["cid"] != current["cid"] or source.get("url") != current["url"]:
        raise ValueError()


# 启用会话时只通过 stdin 发送本次快照，不暴露到参数、环境、Cookie 文件或任务快照。
def read_parts(url, stop=None, proxy="", *, cookies=None):
    from ..errors import AppError
    from .process import run_process
    from ..util.media_process_errors import stream_failure

    args = [sys.executable, str(Path(__file__).resolve()), url, proxy]
    credentials = download_cookie_snapshot(cookies)
    stage = "bilibili_parts"
    extra = {"input_text": json.dumps(credentials)} if credentials else {}
    if credentials:
        args.append("--session-stdin")
    try:
        raw = run_process(args, 45, stop=stop, stage=stage, **extra)
    except AppError as exc:
        if exc.code in {"download_interrupted", "video_download_timeout"} or getattr(exc, "details", {}).get("stage") == stage:
            raise
        raise stream_failure({"reason": "worker_protocol_invalid"}, stage) from None
    try:
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError()
        if "error" not in result:
            _validate_parts_result(result)
            return result
    except (ValueError, TypeError, OverflowError):
        raise AppError("video_parse_failed", PARTS_FAILED, 500, stage=stage,
                       reason="worker_protocol_invalid") from None
    error = result["error"]
    if isinstance(error, str) and error in INPUT_ERRORS:
        reason = {PART_INVALID: "invalid_part", PART_NOT_FOUND: "part_not_found"}.get(error, "invalid_link")
        raise AppError("video_link_invalid", error, stage=stage, reason=reason)
    raise stream_failure(result, stage)



if __name__ == "__main__":
    try:
        if len(sys.argv) == 4 and sys.argv[3] == "--session-stdin":
            credentials = download_cookie_snapshot(json.load(sys.stdin))
            if not credentials:
                raise PartsReadError("upstream_invalid_schema")
            result = _read(sys.argv[1], sys.argv[2], cookies=credentials)
        else:
            result = _read(*sys.argv[1:])
    except PartsInputError as exc:
        result = {"error": str(exc)}
    except PartsReadError as exc:
        result = {"error": True, "reason": exc.reason, "status": exc.status, "provider_code": exc.provider_code}
    except json.JSONDecodeError:
        result = {"error": True, "reason": "upstream_invalid_json"}
    except Exception as exc:
        reason, status = transport_failure(exc)
        result = {"error": True, "reason": reason, "status": status}
    print(json.dumps(result, ensure_ascii=False))
