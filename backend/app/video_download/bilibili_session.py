"""扫码会话和本机登录凭据；公开接口不返回 Cookie。"""
import base64
from http.cookies import SimpleCookie
import io
import json
import os
import re
import threading
import time
from fastapi import APIRouter
from pydantic import BaseModel, Field
from .bilibili import download_cookie_snapshot
from .bilibili_client import BilibiliClient, BilibiliError, COOKIE_NAMES
from ..util.private_storage import persistence_supported, protect


def qr_image(url):
    import qrcode
    output = io.BytesIO()
    qrcode.make(url).save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode()


def _navigation_state(payload):
    if not isinstance(payload, dict) or type(payload.get("code")) is not int:
        return "unknown"
    if payload["code"] == -101:
        return "expired"
    data = payload.get("data")
    if payload["code"] != 0 or not isinstance(data, dict):
        return "unknown"
    logged_in = data.get("isLogin")
    if type(logged_in) is not bool:
        return "unknown"
    return "logged_in" if logged_in else "expired"


# 失败只携带已知分类和公开整数，不包含上游文案、地址、图像或登录凭据。
_QR_REASONS = {"dns_failed", "proxy_failed", "tls_certificate", "tls_handshake",
               "transport_failed", "upstream_timeout", "upstream_http", "network_failed",
               "provider_rejected", "invalid_response", "response_too_large", "qr_render_failed"}


def _qr_failure(error):
    if not isinstance(error, BilibiliError):
        return {"reason": "unexpected"}
    reason = error.diagnosis
    failure = {"reason": reason if isinstance(reason, str) and reason in _QR_REASONS else "unexpected"}
    if type(error.upstream_status) is int and 300 <= error.upstream_status <= 599:
        failure["upstream_status"] = error.upstream_status
    if type(error.provider_code) is int and -(2**31) <= error.provider_code < 2**31:
        failure["provider_code"] = error.provider_code
    return failure


class BilibiliSessions:
    def __init__(self, data_dir, proxy=lambda: ""):
        self.path = data_dir / "_private" / "bilibili-session.bin"
        self.proxy = proxy
        self.lock = threading.RLock()
        self.records = {}
        self.current = None
        self.revision = 0
        self.state, self.warning, self.persistent = "logged_out", "", False
        self._cookies = {}
        if self.path.exists() and persistence_supported():
            try:
                saved = json.loads(protect(self.path.read_bytes(), decrypt=True))
                if not download_cookie_snapshot(saved):
                    raise ValueError()
                self._cookies = saved
                self.state, self.persistent = "unknown", True
            except Exception:
                self.warning = "已保存的 B 站登录无法读取，请重新登录。"

    def cookies(self):
        with self.lock:
            return dict(self._cookies)

    def download_cookies(self):
        with self.lock:
            # 未确认的会话仍可用于验证，但不随下载请求发送。
            return download_cookie_snapshot(self._cookies) if self.state == "logged_in" else {}

    def public(self):
        return {"state": self.state, "persistent": self.persistent,
                "can_persist": persistence_supported(), "warning": self.warning}

    # 在锁外验证登录，再按会话修订号发布结果，防止覆盖期间发生的退出。
    def status(self):
        with self.lock:
            cookies, revision = self.cookies(), self.revision
            if not cookies:
                return self.public()
        try:
            state = _navigation_state(BilibiliClient(self.proxy()).navigation(cookies))
        except BilibiliError:
            state = "unknown"
        with self.lock:
            if revision == self.revision:
                self.state = state
                if state == "expired":
                    self._cookies = {}
                    self.revision += 1
            return self.public()

    def _record(self, identifier):
        record = self.records.get(identifier)
        if not record:
            return {"id": identifier, "state": "expired"}
        if record["expires"] <= time.monotonic():
            record["state"] = "expired"
            record.pop("cookies", None)
            record.pop("key", None)
        return record

    # 每次新扫码取消旧登录尝试，二维码和临时凭据只归属当前记录。
    def start(self, identifier):
        with self.lock:
            now = time.monotonic()
            self.records = {key: value for key, value in self.records.items() if value["expires"] > now}
            if identifier in self.records:
                existing = self._record(identifier)
                result = {"id": identifier, "state": existing["state"]}
                if existing["state"] == "failed" and "failure" in existing:
                    result["failure"] = existing["failure"]
                return result
            for old in self.records.values():
                old["state"] = "cancelled"
                old.pop("cookies", None)
                old.pop("key", None)
            record = {"id": identifier, "state": "creating", "expires": now + 180}
            self.records[identifier] = record
            self.current = identifier
        try:
            response = BilibiliClient(self.proxy()).request(
                "https://passport.bilibili.com/x/passport-login/web/qrcode/generate",
                {"source": "main-fe-header"})[0]
            code = response.get("code")
            if type(code) is not int:
                raise BilibiliError("invalid_response")
            if code != 0:
                raise BilibiliError("provider_rejected", provider_code=code)
            data = response.get("data")
            if not isinstance(data, dict) or any(
                    not isinstance(data.get(key), str) or not data[key].strip() for key in ("qrcode_key", "url")):
                raise BilibiliError("invalid_response")
            try:
                image = qr_image(data["url"])
            except Exception:
                raise BilibiliError("qr_render_failed") from None
        except Exception as error:
            with self.lock:
                if record["state"] == "creating":
                    record.update(state="failed", failure=_qr_failure(error))
                result = {"id": identifier, "state": record["state"]}
                if record["state"] == "failed":
                    result["failure"] = record["failure"]
                return result
        with self.lock:
            if self._record(identifier) is not record or record["state"] != "creating":
                return {"id": identifier, "state": "cancelled"}
            record.update(state="waiting", key=data["qrcode_key"])
            return {"id": identifier, "state": "waiting", "image": image, "expires_in": 180}

    # 验证扫码结果和登录有效性后才发布会话，支持时沿用 DPAPI 密文保存。
    def poll(self, identifier):
        with self.lock:
            record = self._record(identifier)
            if record["state"] not in {"waiting", "scanned", "unknown"} or self.current != identifier:
                return {"id": identifier, "state": record["state"], **({"session": self.public()} if record["state"] == "success" else {})}
            candidate = record.get("cookies")
            key = record["key"]
        try:
            client = BilibiliClient(self.proxy())
            if not candidate:
                payload, headers = client.request(
                    "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
                    {"qrcode_key": key, "source": "main-fe-header"})
                data = payload.get("data")
                code = data.get("code") if payload.get("code") == 0 and isinstance(data, dict) else None
                state = ({86101: "waiting", 86090: "scanned", 86038: "expired", 0: "success"}.get(code, "unknown")
                         if type(code) is int else "unknown")
                if state == "success":
                    candidate = {}
                    for header in headers:
                        parsed = SimpleCookie()
                        parsed.load(header)
                        candidate.update({name: parsed[name].value for name in COOKIE_NAMES if name in parsed})
                    if not download_cookie_snapshot(candidate):
                        candidate = None
                        raise BilibiliError("credentials_missing")
                    if not candidate.get("buvid3"):
                        try:
                            fingerprint = client.request("https://api.bilibili.com/x/frontend/finger/spi")[0]
                            buvid = (fingerprint.get("data") or {}).get("b_3")
                            if buvid:
                                candidate["buvid3"] = buvid
                        except BilibiliError:
                            pass
            else:
                state = "success"
            if state == "success":
                verified = _navigation_state(client.navigation(candidate))
                if verified != "logged_in":
                    state = "failed" if verified == "expired" else "unknown"
        except BilibiliError:
            state = "unknown"
        with self.lock:
            if (self._record(identifier) is not record or self.current != identifier
                    or record["state"] not in {"waiting", "scanned", "unknown"}):
                state = self._record(identifier)["state"] if self.current == identifier else "cancelled"
                return {"id": identifier, "state": state, **({"session": self.public()} if state == "success" else {})}
            if candidate:
                record["cookies"] = candidate
            record["state"] = state
            if state == "success":
                self._cookies, self.state = candidate, "logged_in"
                self.revision += 1
                self.persistent, self.warning = False, ""
                if persistence_supported():
                    try:
                        encrypted = protect(json.dumps(candidate).encode())
                        self.path.parent.mkdir(parents=True, exist_ok=True)
                        temporary = self.path.with_suffix(".tmp")
                        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                        with os.fdopen(fd, "wb") as file:
                            file.write(encrypted)
                        temporary.replace(self.path)
                        self.persistent = True
                    except Exception:
                        self.warning = "登录成功，但未能保存到本机；仅本次运行有效。"
                        try:
                            self.path.with_suffix(".tmp").unlink(missing_ok=True)
                        except OSError:
                            pass
                else:
                    self.warning = "当前系统仅支持本次运行登录，重启后需重新扫码。"
                record.pop("cookies", None)
                record.pop("key", None)
            return {"id": identifier, "state": state, **({"session": self.public()} if state == "success" else {})}

    def cancel(self, identifier):
        with self.lock:
            self.records[identifier] = {"id": identifier, "state": "cancelled", "expires": time.monotonic() + 180}
            if self.current == identifier:
                self.current = None
            return {"state": "cancelled"}

    def logout(self):
        with self.lock:
            # 删除失败时保留原状态，避免界面声称已退出但重启后又恢复。
            self.path.with_suffix(".tmp").unlink(missing_ok=True)
            self.path.unlink(missing_ok=True)
            self._cookies = {}
            self.revision += 1
            self.state, self.warning, self.persistent = "logged_out", "", False
            self.records.clear()
            self.current = None
            return self.public()


class LoginInput(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


def bilibili_router(sessions):
    router = APIRouter(prefix="/api/v1/bilibili", tags=["bilibili"])
    router.add_api_route("/session", sessions.status, methods=["GET"])
    router.add_api_route("/session", sessions.logout, methods=["DELETE"])

    @router.post("/login")
    def start(value: LoginInput):
        return sessions.start(value.id)

    @router.post("/login/{identifier}/poll")
    def poll(identifier: str):
        return sessions.poll(identifier)

    @router.delete("/login/{identifier}")
    def cancel(identifier: str):
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            return {"state": "cancelled"}
        return sessions.cancel(identifier)
    return router
