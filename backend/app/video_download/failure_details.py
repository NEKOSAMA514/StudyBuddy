"""只传递分类和数值；不跨进程传送供应商文本。"""
import re
import socket
import ssl

NETWORK_REASONS = {"upstream_http", "dns_failed", "tls_certificate", "tls_handshake", "proxy_failed", "transport_failed", "upstream_timeout"}



def http_status(value):
    return value if type(value) is int and 300 <= value <= 599 else None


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
