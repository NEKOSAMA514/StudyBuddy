"""Device-bound Bilibili media is read with a no-redirect, cookie-free yt-dlp transport."""
from functools import cached_property
from http.cookiejar import DefaultCookiePolicy
from io import StringIO
import json
import sys
from urllib.parse import unquote_plus, urlsplit


# Exact Bilibili CDN tenant documented by yt-dlp #18141 and #17847.
BILI_AKAMAI_MEDIA_HOST = "upos-hz-mirrorakam.akamaized.net"
_DEVICE_FIELDS = {"buvid", "buvid3"}
_UNSAFE_HEADERS = {"cookie", "authorization", "proxy-authorization", "ytdl-request-proxy",
                   "host", ":authority", "x-forwarded-host", "forwarded"}


def _https_url(url):
    if not isinstance(url, str) or "\\" in url or any(ord(ch) < 33 for ch in url) or "#" in url:
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme == "https" and parsed.hostname
                and parsed.username is None and parsed.password is None and parsed.port in (None, 443)):
            return parsed
    except ValueError:
        pass
    return None


def _query_fields(parsed):
    return [(unquote_plus(name), unquote_plus(value)) for part in parsed.query.split("&")
            for name, _, value in [part.partition("=")]]


def is_bili_media_host(host):
    return any(host == suffix or host.endswith("." + suffix) for suffix in ("bilivideo.com", "bilivideo.cn"))


def _device_value(parsed):
    fields = [(key, value) for key, value in _query_fields(parsed) if key.strip().casefold() in _DEVICE_FIELDS]
    if len(fields) == 1 and fields[0][0] == "buvid" and fields[0][1]:
        return fields[0][1]
    return None


def partner_device_value(url):
    parsed = _https_url(url)
    return _device_value(parsed) if parsed is not None and parsed.hostname == BILI_AKAMAI_MEDIA_HOST else None


def is_direct_https_format(info):
    return (info.get("protocol") == "https" and _https_url(info.get("url")) is not None
            and not any(info.get(key) for key in ("manifest_url", "fragments", "fragment_base_url",
                                                   "is_live", "section_start", "section_end")))


def partner_device_targets(info):
    formats = info.get("formats") if isinstance(info, dict) else None
    if not isinstance(formats, list):
        return {}
    targets, first_party = {}, {}
    for fmt in formats:
        if not isinstance(fmt, dict) or not is_direct_https_format(fmt):
            continue
        url = fmt["url"]
        parsed = _https_url(url)
        device = _device_value(parsed)
        if device and parsed.hostname == BILI_AKAMAI_MEDIA_HOST:
            targets[url] = device
        elif device and is_bili_media_host(parsed.hostname):
            first_party[url] = device
    # A partner candidate protects the entire job, even when both selected tracks
    # are first-party. Bind only original URLs from this snapshot to the same device.
    devices = set(targets.values())
    targets.update((url, device) for url, device in first_party.items() if device in devices)
    return targets


class PartnerScope:
    def __init__(self, targets):
        self._targets = frozenset(targets)
        self._devices = frozenset(targets.values())

    def _has_device(self, text):
        decoded = unquote_plus(text)
        return any(value in text or value in decoded or value in unquote_plus(decoded) for value in self._devices)

    def _check_url(self, url, error_type):
        parsed = _https_url(url)
        if parsed is None:
            raise error_type("Protected media requires a direct HTTPS address")
        if url not in self._targets and (
                any(key.strip().casefold() in _DEVICE_FIELDS for key, _ in _query_fields(parsed)) or self._has_device(url)):
            raise error_type("Protected device data cannot leave its approved media address")

    def _check_headers(self, headers, error_type):
        if any(name.strip().lower() in _UNSAFE_HEADERS or self._has_device(str(value))
               for name, value in headers.items()):
            raise error_type("Protected media does not permit credential or authority override headers")

    def check_format(self, info, error_type):
        if not is_direct_https_format(info):
            raise error_type("Protected media requires separate native HTTPS tracks")
        self._check_url(info["url"], error_type)
        self._check_headers(info.get("http_headers") or {}, error_type)

    def send(self, director, request):
        from yt_dlp.networking.exceptions import RequestError, UnsupportedRequest

        self._check_url(request.url, RequestError)
        self._check_headers(request.headers, RequestError)
        if (request.method != "GET" or request.data is not None or request.proxies
                or request.extensions.get("cookiejar") is not None):
            raise RequestError("Unsupported protected media request")

        # Use only the first backend yt-dlp normally validates. Do not allow its
        # outer director to fall back after a guard rejection or HTTP refusal.
        for handler in director._get_handlers(request):
            try:
                handler.validate(request)
            except UnsupportedRequest:
                continue
            if handler.RH_KEY != "Requests":
                break
            session = handler._get_instance(cookiejar=handler._get_cookiejar(request),
                                            legacy_ssl_support=request.extensions.get("legacy_ssl"))
            send = session.send

            def guarded_send(prepared, **kwargs):
                self._check_url(prepared.url, RequestError)
                self._check_headers(prepared.headers, RequestError)
                if (prepared.method != "GET" or prepared.body is not None or kwargs.get("verify") is False
                        or (request.url in self._targets and prepared.url != request.url)):
                    raise RequestError("Protected media request changed during preparation")
                # Requests follows redirects below yt-dlp's public urlopen API.
                # Prevent all redirects before handing the request to its adapter.
                kwargs["allow_redirects"] = False
                return send(prepared, **kwargs)

            session.send = guarded_send
            try:
                return handler.send(request)
            finally:
                session.send = send
        raise RequestError("No supported no-redirect transport for protected media")


def protected_downloader(base, scope):
    from yt_dlp.cookies import YoutubeDLCookieJar
    from yt_dlp.downloader import HttpFD, get_suitable_downloader
    from yt_dlp.utils import DownloadError

    class ProtectedYoutubeDL(base):
        @cached_property
        def cookiejar(self):
            cookiejar = YoutubeDLCookieJar()
            cookiejar.set_policy(DefaultCookiePolicy(allowed_domains=()))
            return cookiejar

        @cached_property
        def _request_director(self):
            director = super()._request_director
            director.send = lambda request: scope.send(director, request)
            return director

        def download(self, url_list):
            raise DownloadError("Protected media cannot fall back to another extraction")

        def process_info(self, info_dict):
            for track in info_dict.get("requested_formats") or [info_dict]:
                scope.check_format(track, DownloadError)
            return super().process_info(info_dict)

        def dl(self, name, info, subtitle=False, test=False):
            scope.check_format(info, DownloadError)
            if (subtitle or self.params.get("external_downloader")
                    or get_suitable_downloader(info, self.params, to_stdout=(name == "-")) is not HttpFD):
                raise DownloadError("An external downloader is not allowed for protected media")
            return super().dl(name, info, subtitle, test)

    return ProtectedYoutubeDL


def main():
    import yt_dlp

    payload = sys.stdin.read()
    try:
        targets = partner_device_targets(json.loads(payload))
    except (ValueError, TypeError, RecursionError):
        targets = {}
    if not targets:
        raise SystemExit("No protected media addresses in private snapshot")
    original = yt_dlp.YoutubeDL
    yt_dlp.YoutubeDL = protected_downloader(original, PartnerScope(targets))
    stdin = sys.stdin
    sys.stdin = StringIO(payload)
    try:
        yt_dlp.main(sys.argv[1:])
    finally:
        sys.stdin = stdin
        yt_dlp.YoutubeDL = original


if __name__ == "__main__":
    main()
