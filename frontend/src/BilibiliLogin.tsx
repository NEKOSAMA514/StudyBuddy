import type { BilibiliSession, LoginFailure } from "./types";
import { useEffect, useRef, useState } from "react";
import { apiUrl, requestJSON } from "./api";

type LoginState = "choice" | "creating" | "waiting" | "scanned" | "expired" | "unknown" | "failed" | "success" | "cancelled";
type LoginResponse = { id: string; state: Exclude<LoginState, "choice">; image?: string; session?: BilibiliSession; failure?: LoginFailure };

const loginFailureMessages: Record<string, string> = {
  dns_failed: "当前运行环境无法解析 B 站登录域名，尚未连接到 B 站。",
  proxy_failed: "当前运行环境无法连接已设置的网络代理。",
  tls_certificate: "B 站登录连接的证书校验失败。",
  tls_handshake: "无法建立到 B 站登录服务的安全连接。",
  transport_failed: "当前运行环境无法连接 B 站登录服务。",
  upstream_timeout: "等待 B 站登录服务响应超时。",
  upstream_http: "B 站登录服务未能完成请求。",
  network_failed: "未能连接 B 站登录服务。",
  provider_rejected: "B 站未能完成登录请求。",
  credentials_missing: "扫码后未取得完整的登录凭证。",
  credentials_expired: "B 站登录凭证已失效，请重新扫码。",
  invalid_response: "B 站返回的登录数据无法读取或不完整。",
  response_too_large: "B 站返回的登录数据过大。",
  qr_render_failed: "已收到二维码数据，但应用未能生成图像。",
};

export function loginFailureText(failure?: LoginFailure) {
  const message = failure && Object.hasOwn(loginFailureMessages, failure.reason) ? loginFailureMessages[failure.reason] : "";
  if (!message) return "";
  const details: string[] = [];
  if (Number.isInteger(failure?.upstream_status)) details.push("HTTP " + failure!.upstream_status);
  if (Number.isInteger(failure?.provider_code)) details.push("业务码 " + failure!.provider_code);
  return message + (details.length ? "（" + details.join("，") + "）" : "");
}
const messages: Record<LoginState, string> = {
  choice: "", creating: "正在获取二维码…", waiting: "请用 B 站 App 扫码登录",
  scanned: "已扫码，请在手机上确认", expired: "二维码已过期，请刷新",
  unknown: "暂时无法确认登录状态，正在重试…", failed: "登录未完成，请重试",
  success: "登录成功", cancelled: "本次登录已取消，请重试",
};

// 展示一次扫码登录流程，成功后将服务器确认的会话交给调用方。
export function BilibiliLogin({ immediate, canContinue, session, onClose, onContinue, onSuccess }: {
  immediate: boolean; canContinue: boolean; session: BilibiliSession | null;
  onClose: () => void; onContinue: () => void; onSuccess: (session: BilibiliSession) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const control = useRef<{ id?: string; controller?: AbortController; timer?: number; version: number }>({ version: 0 });
  const [state, setState] = useState<LoginState>("choice");
  const [image, setImage] = useState("");
  const [applicationFailure, setApplicationFailure] = useState("");

  // 关闭或刷新二维码时取消旧轮询，并尽力释放对应的后端登录尝试。
  function cancel() {
    const current = control.current;
    current.version++;
    current.controller?.abort();
    window.clearTimeout(current.timer);
    if (current.id) void fetch(apiUrl("/bilibili/login/" + current.id), { method: "DELETE", keepalive: true }).catch(() => {});
    current.id = undefined;
  }

  // 为每次扫码建立独立编号和请求代次，旧二维码结果不能覆盖新流程。
  async function start() {
    cancel();
    const current = control.current;
    const version = current.version;
    const id = crypto.randomUUID().replaceAll("-", "");
    const controller = new AbortController();
    current.id = id;
    current.controller = controller;
    setState("creating");
    setImage("");
    setApplicationFailure("");
    const valid = () => control.current.version === version && !controller.signal.aborted;
    async function poll() {
      try {
        const result = await requestJSON<LoginResponse>(apiUrl("/bilibili/login/" + id + "/poll"), {
          method: "POST", signal: controller.signal,
        });
        if (!valid()) return;
        setState(result.state);
        setApplicationFailure(loginFailureText(result.failure));
        if (result.state === "success" && result.session) {
          onSuccess(result.session);
        } else if (["waiting", "scanned", "unknown"].includes(result.state)) {
          current.timer = window.setTimeout(() => void poll(), 2000);
        }
      } catch {
        if (valid()) { setState("failed"); setApplicationFailure(""); }
      }
    }
    try {
      const result = await requestJSON<LoginResponse>(apiUrl("/bilibili/login"), {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }),
        signal: controller.signal,
      });
      if (!valid()) return;
      setState(result.state);
      setImage(result.image || "");
      if (result.state === "failed") setApplicationFailure(loginFailureText(result.failure) || "未能获取登录二维码，请重试。");
      if (result.state === "waiting") current.timer = window.setTimeout(() => void poll(), 1000);
    } catch {
      if (valid()) setState("failed");
    }
  }

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    if (immediate) void start();
    return () => { cancel(); element.close(); };
    // 此弹窗独立持有本次登录；关闭和重新打开会建立新的会话。
  }, []);

  return <dialog ref={dialog} className="settings-dialog bilibili-login-dialog" aria-label="B 站登录"
    onCancel={event => { event.preventDefault(); event.stopPropagation(); onClose(); }}>
    <button type="button" className="dialog-close" aria-label="关闭 B 站登录" onClick={onClose}>×</button>
    <h2>扫码登录 B 站</h2>
    <p>登录凭证仅用于验证 B 站登录、按需解析和下载 B 站视频，以及获取平台字幕。字幕不可用时使用本地语音转写。</p>
    {session?.can_persist === false && <p>当前系统仅支持本次运行登录，重启后需重新扫码。</p>}
    {image && <img className="bilibili-login-qr" src={image} alt="B 站登录二维码" />}
    {state === "choice" && session?.state === "unknown" && session.failure && <p>暂时无法确认登录状态。{loginFailureText(session.failure)}</p>}
    {state !== "choice" && <p role="status">{state === "unknown" && applicationFailure}
      {state === "failed" && applicationFailure ? applicationFailure : messages[state]}</p>}
    <div className="bilibili-login-actions">
      {state === "choice" ? <button type="button" className="primary" onClick={() => void start()}>扫码登录</button>
        : <button type="button" className="secondary" disabled={state === "creating"} onClick={() => void start()}>
          {["expired", "waiting", "scanned", "unknown"].includes(state) ? "刷新二维码" : "重新扫码"}
        </button>}
      {canContinue && <button type="button" className="secondary" onClick={onContinue}>暂不登录</button>}
      <button type="button" className="secondary" onClick={onClose}>取消</button>
    </div>
  </dialog>;
}
