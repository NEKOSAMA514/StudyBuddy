"""受限的 B 站登录取流子进程；登录凭据仅由 stdin 传入。"""
from io import BytesIO
import json
import re
import sys
from urllib.parse import parse_qs, unquote, unquote_plus, urlsplit, urlunsplit

if __package__:
    from .bilibili import _view_pool, download_cookie_snapshot
    from .bilibili_client import COOKIE_NAMES, MAX_BYTES
    from .partner_device_download import (BILI_AKAMAI_MEDIA_HOST, is_bili_media_host, is_direct_https_format,
                                          partner_device_value)
    from .failure_details import transport_failure
else:
    from bilibili import _view_pool, download_cookie_snapshot
    from bilibili_client import COOKIE_NAMES, MAX_BYTES
    from partner_device_download import (BILI_AKAMAI_MEDIA_HOST, is_bili_media_host, is_direct_https_format,
                                         partner_device_value)
    from failure_details import transport_failure


API_PATHS = {"/x/player/pagelist", "/x/web-interface/nav", "/x/web-interface/wbi/view/detail",
             "/x/player/wbi/playurl"}
VIDEO_PATH = re.compile(r"/video/(BV[0-9A-Za-z]{10})/?")
PART_QUERY = re.compile(r"p=([1-9][0-9]{0,8})")
PRIVATE_NAMES = frozenset({
    "cookie", "cookies", "cookiejar", "set_cookie", "authorization", "proxy_authorization",
    "access_token", "refresh_token", "auth_token", "token", "auth", "api_key", "apikey",
    "password", "session_id", "sessionid", "dedeuserid__ckmd5",
    *(name.casefold() for name in COOKIE_NAMES),
})
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def _private_name(value):
    return unquote_plus(value).strip().casefold().replace("-", "_") in PRIVATE_NAMES


def sanitize_info(info, cookies=None, *, for_download=False, _scoped_bili_source=False):
    """删除登录字段/查询项；普通媒体签名可留给下载，但不能进入公开结果。"""
    credentials = download_cookie_snapshot(cookies)
    values = {v for v in credentials.values() if v}
    # 用户编号等短值只能按查询值精确匹配，不能全局替换正常路径、标题或清晰度。
    secrets = {v for k, v in credentials.items() if k in {"SESSDATA", "bili_jct"} and len(v) >= 8}
    secrets.update(unquote(v) for v in tuple(secrets))

    def includes_secret(value):
        return any(s and s in unquote(value) for s in secrets)

    # 只在私有下载数据内保留 CDN 签名中的非认证标识。
    media_ids = {"mid": "DedeUserID", "buvid": "buvid3"}
    media_collections = {"formats", "requested_formats", "requested_downloads", "fragments"}
    media_urls = {"url", "manifest_url", "fragment_base_url"}

    def clean(value, *, media_context=False, media_url=False, fragment=False, relative_path=False,
              private_root=False, format_row=False, direct_device_url=False):
        if isinstance(value, dict):
            return {key: clean(item, media_context=media_context and key in media_collections,
                               media_url=media_context and (key in media_urls or fragment and key == "path"),
                               fragment=media_context and key == "fragments",
                               relative_path=media_context and fragment and key == "path",
                               format_row=private_root and key == "formats",
                               direct_device_url=format_row and key == "url" and is_direct_https_format(value))
                    for key, item in value.items()
                    if isinstance(key, str) and not _private_name(key) and not includes_secret(key)
                    and not (for_download and key in {"webpage_url", "original_url"})}
        if isinstance(value, list):
            return [clean(item, media_context=media_context, media_url=media_url, fragment=fragment,
                          relative_path=relative_path, format_row=format_row) for item in value]
        if not isinstance(value, str):
            return value
        if media_url or value.lower().startswith(("https://", "http://", "//")):
            try:
                parsed = urlsplit(value)
                if parsed.username is not None or parsed.password is not None or includes_secret(parsed.path):
                    return ""
                host = parsed.hostname or ""
                if media_url:
                    relative = (relative_path and not parsed.scheme and not parsed.netloc
                                and bool(parsed.path) and not value.startswith("//"))
                    if (not value or "\\" in value or any(char.isspace() or ord(char) < 32 for char in value)
                            or parsed.fragment or (not relative and (
                                parsed.scheme != "https" or not host or parsed.port not in (None, 443)))):
                        return ""
            except ValueError:
                return ""
            # 只在已知签发域保留现有非认证标识例外；不扩大到共享 CDN。
            allow_media_ids = media_url and is_bili_media_host(host)
            partner_media = media_url and host == BILI_AKAMAI_MEDIA_HOST
            allow_partner_uid = partner_media and _scoped_bili_source
            # 设备例外只能落在下载入口会强制无重定向的直连 formats[].url。
            partner_device = (partner_device_value(value)
                              if allow_partner_uid and direct_device_url else None)
            components = []
            for part in parsed.query.split("&"):
                name, _, item = part.partition("=")
                decoded = unquote_plus(item)
                matching = {key for key, secret in credentials.items() if decoded == secret}
                field = unquote_plus(name)
                verified_partner_device = (field == "buvid" and decoded == partner_device
                                           and matching == {"buvid3"})
                permitted_id = (matching == {media_ids.get(field)} and (
                    allow_media_ids or (allow_partner_uid and field == "mid"
                                        and decoded.isascii() and decoded.isdecimal())
                    or verified_partner_device))
                invalid_partner_device = (partner_media and field.strip().casefold() in {"buvid", "buvid3"}
                                          and not verified_partner_device)
                if (invalid_partner_device or _private_name(name) or (decoded in values and not permitted_id)
                        or includes_secret(part)):
                    if media_url:
                        return ""  # 不能安全原样交付的媒体地址不能参与选流。
                    continue
                components.append(part)
            if media_url:
                return "" if includes_secret(value) else value
            return urlunsplit(parsed._replace(query="&".join(components),
                                              fragment="" if includes_secret(parsed.fragment) else parsed.fragment))
        return "" if includes_secret(value) else value

    return clean(info, media_context=for_download, private_root=for_download)


def is_usable_private_format(item):
    """检查已脱敏格式；不让空地址或删掉了一段的媒体进入画质列表。"""
    if not isinstance(item.get("url"), str) or not item["url"]:
        return False
    base_url = item.get("fragment_base_url")
    if any(value is not None and (not isinstance(value, str) or not value)
           for value in (item.get("manifest_url"), base_url)):
        return False
    fragments = item.get("fragments")
    if fragments is None:
        return True
    return (isinstance(fragments, list) and bool(fragments)
            and all(isinstance(fragment, dict)
                    and not any(fragment.get(key) == "" for key in ("url", "path"))
                    and (isinstance(fragment.get("url"), str) and bool(fragment["url"])
                         or isinstance(base_url, str) and base_url and isinstance(fragment.get("path"), str)
                         and bool(fragment["path"]))
                    for fragment in fragments))


def _https_target(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443) or parsed.fragment):
        raise ValueError("invalid_bilibili_target")
    return parsed


class StreamReadError(Exception):
    def __init__(self, status=None, *, reason="internal_error", provider_code=None):
        self.provider_code = provider_code
        self.status = status
        self.reason = reason
        super().__init__("bilibili_stream_unavailable")


class _Quiet:
    def debug(self, *args, **kwargs): pass
    def warning(self, *args, **kwargs): pass
    def error(self, *args, **kwargs): pass


def extract_authenticated(url, proxy, cookies, *, cid=None):
    from urllib3.util import Timeout
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor.bilibili import BiliBiliIE
    from yt_dlp.networking import Request, Response
    from yt_dlp.networking.exceptions import HTTPError, RequestError

    page = _https_target(url)
    path, part = VIDEO_PATH.fullmatch(page.path), PART_QUERY.fullmatch(page.query)
    credentials = download_cookie_snapshot(cookies)
    if (page.hostname != "www.bilibili.com" or not path or not part or not credentials
            or (cid is not None and (type(cid) is not int or cid <= 0))):
        raise StreamReadError()
    bvid, page_number = path[1], part[1]
    # 分 P 清单的源链接可以没有尾斜杠；认证取流始终请求无需跳转的网页地址。
    # 先验证原输入，再将提取器、Referer 和请求白名单对齐到同一个规范路径及 p。
    page = page._replace(netloc="www.bilibili.com", path=f"/video/{bvid}/")
    url = page.geturl()
    cookie_header = "; ".join(f"{name}={value}" for name, value in credentials.items())
    last_status = None
    last_provider_code = None
    page_provider_code = None

    class LoggedInIE(BiliBiliIE):
        @classmethod
        def ie_key(cls):
            return BiliBiliIE.ie_key()

        @property
        def is_logged_in(self):
            # 仅影响锁定提取器选择登录流程；不把凭据放入通用 CookieJar。
            return True

        def raise_login_required(self, *args, **kwargs):
            # The extractor explicitly refused playback; this is not an HTTP status or proof of cookie expiry.
            raise StreamReadError(reason="login_required")

        def _get_chapters(self, *args, **kwargs):
            # 画质提取不需要读取字幕/章节，也不需要给它们扩大凭据范围。
            return None

    try:
        with _view_pool(proxy) as pool:
            class ScopedDownloader(YoutubeDL):
                def urlopen(self, req):
                    nonlocal last_status, last_provider_code, page_provider_code
                    if not isinstance(req, Request) or req.method != "GET" or req.data is not None:
                        raise StreamReadError() from None
                    try:
                        dest = _https_target(req.url)
                    except ValueError:
                        raise StreamReadError() from None
                    if dest.hostname == "www.bilibili.com":
                        allowed = dest.path == page.path and dest.query == page.query
                    elif dest.hostname == "api.bilibili.com" and dest.path in API_PATHS:
                        query = parse_qs(dest.query)
                        allowed = not any(_private_name(name) for name in query)
                        if "bvid" in query:
                            allowed = allowed and query["bvid"] == [bvid]
                        if dest.path == "/x/player/wbi/playurl" and cid is not None:
                            allowed = allowed and query.get("bvid") == [bvid] and query.get("cid") == [str(cid)]
                    else:
                        allowed = False
                    if not allowed:
                        raise StreamReadError() from None
                    # 可选的 pagelist 失败不属于实际取流错误。
                    optional = dest.hostname == "api.bilibili.com" and dest.path == "/x/player/pagelist"
                    if not optional:
                        last_status = last_provider_code = None
                    # 请求一律不跟随跳转，不让提取器给 Cookie 选择发送目标。
                    with pool.request("GET", req.url, headers={
                        "User-Agent": USER_AGENT, "Referer": url, "Origin": "https://www.bilibili.com",
                        "Cookie": cookie_header,
                    }, redirect=False, retries=False, preload_content=False,
                        timeout=Timeout(connect=10, read=10)) as response:
                        if response.status != 200:
                            if not optional:
                                last_status = response.status
                            safe_url = urlunsplit(dest._replace(query=""))
                            raise HTTPError(Response(BytesIO(), safe_url, {}, status=response.status))
                        raw = response.read(MAX_BYTES + 1)
                        if len(raw) > MAX_BYTES:
                            raise RequestError("bilibili_response_too_large")
                        headers = {"Content-Type": response.headers.get("Content-Type", "")}
                        # 只读取官方、已放行请求的 JSON 业务码，不携带正文或服务端文案。
                        if (dest.hostname == "api.bilibili.com" and not optional
                                or dest.hostname == "www.bilibili.com" and (
                                    "json" in headers["Content-Type"].lower() or raw.lstrip().startswith(b"{"))):
                            try:
                                payload = json.loads(raw)
                            except (ValueError, UnicodeError, RecursionError):
                                payload = None
                            code = payload.get("code") if isinstance(payload, dict) else None
                            if type(code) is int and code and -(2**31) <= code < 2**31:
                                if dest.hostname == "www.bilibili.com":
                                    page_provider_code = code
                                else:
                                    last_provider_code = code
                        return Response(BytesIO(raw), req.url, headers, status=200)

            with ScopedDownloader({"quiet": True, "no_warnings": True, "logger": _Quiet(),
                                   "cachedir": False, "noplaylist": True, "skip_download": True,
                                   "http_headers": {"User-Agent": USER_AGENT},
                                   "check_formats": False, "extractor_retries": 0}, auto_init=False) as downloader:
                downloader.add_info_extractor(LoggedInIE())
                info = downloader.extract_info(url, download=False, ie_key=BiliBiliIE.ie_key())
                if not isinstance(info, dict) or info.get("id") != f"{bvid}_p{page_number}":
                    raise StreamReadError()
                return sanitize_info(downloader.sanitize_info(info, remove_private_keys=True), credentials,
                                     for_download=True, _scoped_bili_source=True)
    except StreamReadError:
        raise
    except Exception as exc:
        reason, status = transport_failure(exc)
        if last_status is not None:
            reason, status = "upstream_http", last_status
            last_provider_code = None
        elif reason == "unexpected":
            last_provider_code = last_provider_code if last_provider_code is not None else page_provider_code
            if last_provider_code is not None:
                reason = "provider_rejected"
        else:
            last_provider_code = None
        raise StreamReadError(status, reason=reason, provider_code=last_provider_code) from None


if __name__ == "__main__":
    try:
        private = json.load(sys.stdin)
        cid = private["cid"]
        if type(cid) is not int or cid <= 0:
            raise StreamReadError()
        info = extract_authenticated(sys.argv[1], sys.argv[2], private["cookies"], cid=cid)
        result = {"info": info}
    except StreamReadError as error:
        # 原始异常或不可信响应不能进入合流 stderr、日志或公开错误。
        result = {"error": True, "status": error.status, "reason": error.reason}
        if error.provider_code is not None:
            result["provider_code"] = error.provider_code
    except Exception:
        result = {"error": True, "reason": "internal_error"}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
