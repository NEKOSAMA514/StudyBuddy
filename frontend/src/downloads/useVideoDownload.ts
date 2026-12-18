import { notifyError } from "../notifications";
import { readBilibiliSession, publishBilibiliSession, subscribeBilibiliSession } from "./bilibiliSession";
import { useEffect, useRef, useState } from "react";
import { apiUrl, errorText, isAbortError, ReportedError, requestJSON, type ErrorReference } from "../api";
import type { BilibiliSession } from "../types";

// 识别 BV 号或单个 B 站分享链接，决定是否先展示登录衔接。
function isBilibili(url: string) {
  if (/^BV[0-9A-Za-z]{10}$/.test(url.trim())) return true;
  const links = url.match(/https?:\/\/[^\s<>"'【】（）()，。！？、；]+/gi);
  if (links?.length !== 1) return false;
  try { return ["bilibili.com", "www.bilibili.com", "m.bilibili.com", "b23.tv", "www.b23.tv"].includes(new URL(links[0]).hostname.toLowerCase()); }
  catch { return false; }
}

type BilibiliMode = "auto" | "anonymous";

function bilibiliRequest(url: string, mode: BilibiliMode) {
  return isBilibili(url) ? { bilibili_mode: mode } : {};
}

export type QualityOption = { height: number; ext: string | null; filesize: number | null; approximate: boolean };
type VideoPart = { page: number; cid: number; title: string; duration: number; url: string };
type Metadata = { source?: { platform?: string } | null; url: string; title: string; thumbnail: string | null; duration: number | null; qualities: number[]; default_quality: number | null; quality_options?: QualityOption[]; parts?: VideoPart[]; selected_part?: number };
type DownloadTask = {
  id: string; url: string; quality: number; metadata: Metadata | null; path: string | null;
  status: "running" | "succeeded" | "failed" | "interrupted"; stage: string; progress: number | null;
  error: ErrorReference | null;
  bilibili_mode?: BilibiliMode;
};
const storageKey = "studybuddy.videoDownloadTaskId";
// 在标签页中保存下载任务编号，存储受限时继续依赖当前内存状态。
function storedTask(value?: string | null): string | null {
  try {
    if (value === undefined) return sessionStorage.getItem(storageKey);
    if (value === null) sessionStorage.removeItem(storageKey);
    else sessionStorage.setItem(storageKey, value);
  } catch { /* 当前页继续使用内存状态。 */ }
  return null;
}

// Download creation belongs to the tab. Leaving the view stops its polls, not its receipt.
let pendingStart: AbortController | null = null;
const startListeners = new Set<(task?: DownloadTask) => void>();

function resetTrackedTask() {
  pendingStart?.abort();
  pendingStart = null;
  storedTask(null);
}

export function forgetDownloadedTask(id: string) {
  if (storedTask() === id) storedTask(null);
}

// 管理链接解析、分 P、登录衔接和下载恢复，展示组件只转交操作。
export function useVideoDownload() {
  const [url, setUrl] = useState("");
  const [metadata, setMetadata] = useState<Metadata | null>(null);
  const [quality, setQuality] = useState<number | "">("");
  const [selectedPart, setSelectedPart] = useState(1);
  const [parseError, setParseError] = useState("");
  const previousPart = useRef<{ metadata: Metadata; quality: number | "" } | null>(null);
  const [metadataReady, setMetadataReady] = useState(false);
  const [bilibiliMode, setBilibiliMode] = useState<BilibiliMode>("auto");
  const [bilibiliSession, setBilibiliSession] = useState<BilibiliSession | null>(null);
  const [loginIntent, setLoginIntent] = useState<{ url?: string; immediate: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [parsing, setParsing] = useState(false);
  const [openingFolder, setOpeningFolder] = useState(false);
  const [task, setTask] = useState<DownloadTask | null>(null);
  const [pollingError, setPollingError] = useState(false);
  const [pollVersion, setPollVersion] = useState(0);
  const [identifier, setIdentifier] = useState(() => storedTask());
  const notified = useRef(new Set<string>());
  const freshTask = useRef<string | null>(null);
  const parseController = useRef<AbortController | null>(null);
  const sessionController = useRef<AbortController | null>(null);
  const bilibiliLink = isBilibili(url);
  const running = task?.status === "running";
  const localPath = task?.status === "succeeded" ? task.path : null;
  const pendingPart = !metadataReady ? metadata?.parts?.find(part => part.page === selectedPart) : undefined;
  const displayedDuration = pendingPart?.duration ?? metadata?.duration;

  useEffect(() => {
    function onStartSettled(result?: DownloadTask) {
      setBusy(false);
      if (!result) return;
      freshTask.current = result.id;
      setTask(result);
      setIdentifier(result.id);
    }
    startListeners.add(onStartSettled);
    // The receipt may have arrived between this view's first render and subscription.
    setIdentifier(storedTask());
    setBusy(pendingStart !== null);
    return () => {
      startListeners.delete(onStartSettled);
      parseController.current?.abort();
    };
  }, []);

  useEffect(() => {
    // 已确认的会话变更先取消旧查询，避免迟到结果恢复已退出的状态。
    return subscribeBilibiliSession(session => {
      const controller = sessionController.current;
      controller?.abort();
      if (controller && parseController.current === controller) setBusy(false);
      setBilibiliSession(session);
    });
  }, []);

  useEffect(() => {
    if (!bilibiliLink) return;
    const controller = new AbortController();
    sessionController.current = controller;
    void readBilibiliSession(controller.signal)
      .then(session => { if (!controller.signal.aborted) setBilibiliSession(session); })
      .catch(() => { /* requestJSON 已处理错误；查询失败不改变登录状态。 */ });
    return () => controller.abort();
  }, [bilibiliLink]);

  useEffect(() => {
    if (!identifier) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function poll() {
      try {
        const next = await requestJSON<DownloadTask>(apiUrl(`/video-downloads/${identifier}`), { signal: controller.signal, cache: "no-store" });
        if (controller.signal.aborted) return;
        setPollingError(false);
        setTask(next);
        setUrl(next.url);
        setBilibiliMode(next.bilibili_mode ?? "auto");
        if (next.metadata) { setMetadata(next.metadata); setMetadataReady(true); setQuality(next.quality); setSelectedPart(next.metadata.selected_part ?? 1); }
        if (next.status === "running") {
          freshTask.current = next.id;
          timer = window.setTimeout(() => void poll(), 1000);
        }
        else if (next.error && freshTask.current === next.id && !notified.current.has(next.id)) {
          notified.current.add(next.id);
          notifyError(errorText(next.error));
        }
      } catch (error) {
        if (!isAbortError(error)) setPollingError(true);
      }
    }
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [identifier, pollVersion]);

  // 更换链接或分 P 时取消旧解析，重新确认画质后才允许下载。
  async function loadMetadata(nextUrl: string, mode: BilibiliMode) {
    setBilibiliMode(mode);
    setParseError("");
    parseController.current?.abort();
    const controller = new AbortController();
    parseController.current = controller;
    setBusy(true);
    setParsing(true);
    setMetadataReady(false);
    setQuality("");
    try {
      const result = await requestJSON<Metadata>(apiUrl("/video-downloads/parse"), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: nextUrl, ...bilibiliRequest(nextUrl, mode) }), signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      previousPart.current = null;
      setMetadata(result);
      setMetadataReady(true);
      setUrl(result.url);
      setSelectedPart(result.selected_part ?? 1);
      setQuality(result.default_quality ?? "");
    } catch (error) {
      if (!controller.signal.aborted) setParseError(error instanceof ReportedError ? error.reference?.message || "解析失败，请重试。" : "解析失败，请重试。");
    }
    finally { if (!controller.signal.aborted) { setBusy(false); setParsing(false); } }
  }

  // 普通解析沿用本轮选择；只在自动模式且未确认登录时询问用户。
  async function parse(mode: BilibiliMode = bilibiliMode) {
    setParseError("");
    previousPart.current = null;
    setIdentifier(null);
    resetTrackedTask();
    setTask(null);
    setPollingError(false);
    setMetadata(null);
    if (bilibiliLink && mode === "auto") {
      sessionController.current?.abort();
      parseController.current?.abort();
      const controller = new AbortController();
      parseController.current = controller;
      sessionController.current = controller;
      setBusy(true);
      try {
        const session = await readBilibiliSession(controller.signal);
        if (controller.signal.aborted) return;
        setBilibiliSession(session);
        if (session.state !== "logged_in") {
          setLoginIntent({ url, immediate: false });
          setBusy(false);
          return;
        }
      } catch {
        if (controller.signal.aborted) return;
        setLoginIntent({ url, immediate: false });
        setBusy(false);
        return;
      }
    }
    await loadMetadata(url, mode);
  }

  function continueParsing(mode: BilibiliMode) {
    const nextUrl = loginIntent?.url;
    setLoginIntent(null);
    if (nextUrl) void loadMetadata(nextUrl, mode);
  }

  function clearResult() {
    parseController.current?.abort();
    setBusy(false);
    setParsing(false);
    setParseError("");
    previousPart.current = null;
    setMetadata(null);
    setMetadataReady(false);
    setQuality("");
    setTask(null);
    setIdentifier(null);
    resetTrackedTask();
    setPollingError(false);
  }

  function changeUrl(value: string) {
    if (value === url) return;
    clearResult();
    setUrl(value);
    setBilibiliMode("auto");
  }

  function selectPart(page: number) {
    const part = metadata?.parts?.find(item => item.page === page);
    if (!part) return;
    if (metadata && metadataReady) previousPart.current = { metadata, quality };
    setSelectedPart(page);
    setUrl(part.url);
    setTask(null);
    setIdentifier(null);
    resetTrackedTask();
    void loadMetadata(part.url, bilibiliMode);
  }

  function restorePart() {
    const saved = previousPart.current;
    if (!saved) return;
    clearResult();
    setMetadata(saved.metadata);
    setQuality(saved.quality);
    setUrl(saved.metadata.url);
    setSelectedPart(saved.metadata.selected_part ?? 1);
    setMetadataReady(true);
  }

  // 只按已确认的链接与画质创建下载，并保存任务编号供刷新后读取。
  async function start() {
    if (busy || pendingStart || running || pollingError) return;
    const target = task ? { url: task.url, quality: task.quality, mode: task.bilibili_mode ?? bilibiliMode }
      : metadata && metadataReady && quality !== "" ? { url: metadata.url, quality, mode: bilibiliMode } : null;
    if (!target) return;
    const controller = new AbortController();
    pendingStart = controller;
    setBusy(true);
    let result: DownloadTask | undefined;
    try {
      result = await requestJSON<DownloadTask>(apiUrl("/video-downloads"), {
        method: "POST", headers: { "Content-Type": "application/json" },
        signal: controller.signal, body: JSON.stringify({ url: target.url, quality: target.quality, ...bilibiliRequest(target.url, target.mode) }),
      });
      if (controller.signal.aborted) return;
      storedTask(result.id);
    } catch { /* 请求失败只显示统一通知。 */ }
    finally {
      if (pendingStart === controller) {
        pendingStart = null;
        for (const listener of startListeners) listener(result);
      }
    }
  }

  async function openFolder() {
    if (!task || task.status !== "succeeded") return;
    setOpeningFolder(true);
    try {
      await requestJSON(apiUrl(`/video-downloads/${task.id}/reveal`), {
        method: "POST", signal: AbortSignal.timeout(5000),
      });
    } catch (error) {
      if (!(error instanceof ReportedError)) throw error;
    } finally { setOpeningFolder(false); }
  }

  return {
    input: { parsing, url, metadata, quality, selectedPart, metadataReady, pendingPart, displayedDuration, busy, bilibiliLink,
      parseError, retryParse: () => loadMetadata(url, bilibiliMode), canRestore: !!previousPart.current, restorePart,
      parse, selectPart, selectQuality: setQuality, changeUrl, bilibiliMode },
    download: { task, running, localPath, openingFolder, pollingError, start, openFolder, clearResult,
      retry: () => setPollVersion(value => value + 1) },
    login: { session: bilibiliSession, intent: loginIntent, continueAnonymously: () => continueParsing("anonymous"),
      open: () => setLoginIntent({ immediate: true }), close: () => setLoginIntent(null),
      complete: (session: BilibiliSession) => { publishBilibiliSession(session); continueParsing("auto"); } },
  };
}
