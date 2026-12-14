"""只传递分类和数值；不跨进程传送供应商文本。"""
import socket
import ssl

def http_status(value):
    return value if type(value) is int and 300 <= value <= 599 else None


def transport_failure(exc):
    from urllib3 import exceptions as u
    from yt_dlp.networking import exceptions as y

    stack, seen = [exc], set()
    fallback = "unexpected"
    while stack:
        error = stack.pop()
        if not isinstance(error, BaseException) or id(error) in seen:
            continue
        seen.add(id(error))
        if isinstance(error, y.HTTPError) and http_status(error.status):
            return "upstream_http", error.status
        if isinstance(error, (ssl.SSLCertVerificationError, y.CertificateVerifyError)):
            return "tls_certificate", None
        if isinstance(error, (ssl.SSLError, u.SSLError, y.SSLError)):
            return "tls_handshake", None
        if isinstance(error, (u.ProxyError, y.ProxyError)):
            return "proxy_failed", None
        if isinstance(error, (socket.gaierror, u.NameResolutionError)):
            return "dns_failed", None
        if isinstance(error, (TimeoutError, u.ConnectTimeoutError, u.ReadTimeoutError)) and not isinstance(error, u.NewConnectionError):
            return "upstream_timeout", None
        if isinstance(error, (ConnectionError, u.NewConnectionError, y.TransportError)):
            fallback = "transport_failed"
        stack.extend(getattr(error, name, None) for name in ("__cause__", "cause", "reason", "__context__"))
    return fallback, None
