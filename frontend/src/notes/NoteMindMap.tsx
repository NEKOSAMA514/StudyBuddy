// 状态随笔记版本同步，导图数据在展开或全屏查看时才读取。
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, errorText, ReportedError, type ErrorReference } from "../api";
import { APIProfileSelect } from "../settings/APIProfileSelect";
import { loadAPIProfiles } from "../settings/generationSettings";
import { useScopedRead } from "../shared/useScopedRead";
import { MindMapCanvas, MindMapExport } from "./MindMapCanvas";
import type { MindMap } from "./mindMapLayout";

type MapStatus = { status: "idle" | "generating" | "failed" | "outdated"; map_revision: string | null; error: ErrorReference | null };
type DialogMode = "create" | "replace" | "preview";
// 每个阅读面板已有版本 key。旧请求在面板卸载时取消，服务端生成继续运行。
export function useNoteMindMap(kind: "video" | "document", taskId?: string) {
  const path = taskId ? `/note-mind-maps/${kind}/${encodeURIComponent(taskId)}` : "";
  const [unavailablePath, setUnavailablePath] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<MapStatus | null>(null);
  const [dialog, setDialog] = useState<DialogMode | null>(null);
  const unavailable = unavailablePath === path;
  const enabled = !!path && !unavailable;
  const onReadError = useCallback((error: unknown) => {
    if (error instanceof ReportedError && (error.status === 404 || error.status === 409)) {
      setUnavailablePath(path);
      setReceipt(null);
      setDialog(null);
    }
  }, [path]);
  const reading = useScopedRead<MapStatus>({ identity: path, path, enabled,
    errorMessage: "思维导图状态读取失败。", onError: onReadError });
  const state = enabled ? (reading.confirmed ? reading.data : receipt || reading.data) : null;
  const running = state?.status === "generating";
  const outdated = state?.status === "outdated";
  const revision = state?.map_revision;
  const canCreate = reading.confirmed && state?.status === "idle" && !revision;
  const retry = reading.retry;
  useEffect(() => {
    if (reading.confirmed) setReceipt(null);
  }, [reading.confirmed]);
  useEffect(() => {
    if (!running || reading.loading) return;
    const timer = window.setTimeout(retry, reading.error ? 4000 : 1200);
    return () => window.clearTimeout(timer);
  }, [running, reading.loading, reading.error, retry]);

  const actions = enabled ? [{
    label: revision ? "查看思维导图" : running ? "正在生成思维导图…" : reading.error ? "重新读取思维导图"
      : outdated ? "重新生成思维导图" : "生成思维导图",
    disabled: !revision && (running || (!state && reading.loading)),
    onSelect: () => {
      if (revision) setDialog("preview");
      else if (reading.error) retry();
      else setDialog(outdated ? "replace" : "create");
    },
  }] : [];
  if (revision) actions.push({ label: "重新生成思维导图", disabled: running, onSelect: () => setDialog("replace") });

  async function generate(profile: string, replace: boolean, signal: AbortSignal) {
    try {
      const value = await api<MapStatus>(path, { method: "POST", signal, errorPolicy: "caller",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ llm_profile_id: profile, replace_existing: replace }) });
      if (!signal.aborted) {
        setReceipt(value);
        setDialog(null);
      }
    } finally {
      if (!signal.aborted) retry();
    }
  }

  return { actions, canCreate, dialog: enabled ? dialog : null, setDialog, running, path, revision, generate, retry,
    unavailable, outdated, readError: reading.error,
    generationError: state?.error };
}

function MindMapDialog({ title, children, fullscreen, busy, close }: {
  title: string; children: ReactNode; fullscreen?: boolean; busy?: boolean; close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);
  return <dialog ref={dialog} aria-label={fullscreen ? title : undefined} aria-labelledby={fullscreen ? undefined : heading}
    className={fullscreen ? "mind-map-fullscreen" : "settings-dialog analysis-setup-dialog mind-map-setup"}
    onCancel={event => { event.preventDefault(); if (!busy) close(); }}>
    <button type="button" className="dialog-close" disabled={busy} aria-label="关闭思维导图" onClick={close}>×</button>
    <h2 id={heading}>{title}</h2>
    {children}
  </dialog>;
}

function MindMapSetup({ replace, generate, close }: {
  replace: boolean; generate: (profile: string, replace: boolean, signal: AbortSignal) => Promise<void>;
  close: () => void;
}) {
  const lifetime = useRef<AbortController | null>(null);
  const [profiles, setProfiles] = useState<Awaited<ReturnType<typeof loadAPIProfiles>> | null>(null);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [submitError, setSubmitError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    loadAPIProfiles(controller.signal, "caller").then(value => {
      if (controller.signal.aborted) return;
      setProfiles(value);
      setSelected(value.active_id);
    }).catch(error => {
      if (!controller.signal.aborted) setLoadError(error.message || "无法读取 API 配置。");
    });
    return () => controller.abort();
  }, [attempt]);

  const hasToken = profiles?.profiles.find(profile => profile.id === selected)?.has_token;
  async function submit() {
    if (!hasToken || busy || !lifetime.current) return;
    const { signal } = lifetime.current;
    setBusy(true);
    setSubmitError("");
    try {
      await generate(selected, replace, signal);
    } catch (error) {
      if (!signal.aborted) setSubmitError(error instanceof Error ? error.message : "提交失败，请重试。");
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }
  return <MindMapDialog title={replace ? "重新生成思维导图" : "生成思维导图"} busy={busy} close={close}>
    <p className="muted">用所选模型整理当前版本的笔记，生成可展开、缩放和导出图片的思维导图。</p>
    <form onSubmit={event => { event.preventDefault(); void submit(); }}>
      {profiles ? <>
        <APIProfileSelect profiles={profiles.profiles} value={selected} disabled={busy}
          onChange={id => { setSelected(id); setSubmitError(""); }} />
        {!hasToken && <p className="notice">请先在模型设置中为所选 API 配置填写密钥。</p>}
      </> : loadError ? <div className="reader-state" role="status">
        <span>{loadError}</span><button className="secondary" type="button"
          onClick={() => { setLoadError(""); setAttempt(value => value + 1); }}>重新读取配置</button>
      </div> : <p role="status">正在读取 API 配置…</p>}
      {submitError && <p className="notice" role="alert">{submitError}</p>}
      <div className="settings-actions">
        <button type="button" disabled={busy} onClick={close}>取消</button>
        <button type="submit" className="primary" disabled={!hasToken || busy}>{busy ? "正在提交…" : "开始生成"}</button>
      </div>
    </form>
  </MindMapDialog>;
}

function MapViews({ map, title, expanded }: {
  map: ReturnType<typeof useNoteMindMap>; title: string; expanded: boolean;
}) {
  const fullscreen = map.dialog === "preview";
  const [requested, setRequested] = useState(false);
  const [opened, setOpened] = useState(new Set<string>());
  const [exporting, setExporting] = useState(false);
  useEffect(() => {
    if (expanded || fullscreen) setRequested(true);
  }, [expanded, fullscreen]);
  const checkStatus = map.retry;
  const onError = useCallback((error: unknown) => {
    if (error instanceof ReportedError && (error.status === 404 || error.status === 409)) checkStatus();
  }, [checkStatus]);
  const { data, error, retry } = useScopedRead<MindMap>({
    path: map.path + "/tree", identity: map.path, enabled: requested, errorMessage: "思维导图读取失败。", onError,
  });
  const canvas = (full: boolean) => data
    ? <MindMapCanvas tree={data} opened={opened} setOpened={setOpened} fullscreen={full} onExport={() => setExporting(true)} />
    : <div className="reader-state" role="status"><span>{error || "正在读取思维导图…"}</span>
        {error && <button type="button" className="secondary" onClick={retry}>重新读取</button>}
      </div>;
  return <>
    {expanded && canvas(false)}
    {fullscreen && <MindMapDialog title="思维导图" fullscreen close={() => map.setDialog(null)}>
      {canvas(true)}
    </MindMapDialog>}
    {exporting && data && <MindMapDialog title="导出思维导图" close={() => setExporting(false)}>
      <MindMapExport tree={data} opened={opened} title={title} />
    </MindMapDialog>}
  </>;
}

export function NoteMindMap({ map, title, inlineRegenerate }: {
  map: ReturnType<typeof useNoteMindMap>; title: string; inlineRegenerate?: boolean;
}) {
  const { dialog, setDialog, canCreate, revision, running, generationError, readError, unavailable, outdated } = map;
  const [expanded, setExpanded] = useState(false);
  const close = () => setDialog(null);
  return <>
    {(canCreate || outdated || revision || running || generationError || readError || unavailable) && <section className="note-mind-map" aria-label="思维导图">
      <h4>{unavailable ? "思维导图" : <button type="button" aria-expanded={expanded}
        onClick={() => setExpanded(value => !value)}>思维导图</button>}</h4>
      <div className="mind-map-actions">
        {running && <span role="status">正在生成思维导图…</span>}
        {canCreate && <button type="button" aria-haspopup="dialog" onClick={() => setDialog("create")}>生成思维导图</button>}
        {outdated && <button type="button" aria-haspopup="dialog" onClick={() => setDialog("replace")}>重新生成思维导图</button>}
        {inlineRegenerate && revision && !generationError && expanded && <button type="button" aria-haspopup="dialog"
          disabled={running} onClick={() => setDialog("replace")}>重新生成思维导图</button>}
        {revision && <button type="button" aria-haspopup="dialog" onClick={() => setDialog("preview")}>全屏查看</button>}
      </div>
      {outdated && <span className="muted" role="status">旧版导图不支持逐层展开，请重新生成。原文件会保留。</span>}
      {expanded && !revision && !outdated && !unavailable && !readError && !generationError && <span className="muted">
        {running ? "生成后可在这里查看导图。" : "根据当前笔记生成导图，可展开分支、缩放查看和导出图片。"}
      </span>}
      {generationError && <div className="reader-state" role="status"><span>{errorText(generationError, "思维导图生成失败。")}</span>
        <button type="button" className="secondary" onClick={() => setDialog(revision ? "replace" : "create")}>重试生成</button>
      </div>}
      {readError && <div className="reader-state" role="status"><span>{readError}</span>
        <button type="button" className="secondary" onClick={map.retry}>重新读取</button>
      </div>}
      {unavailable && <p className="muted" role="status">当前笔记版本已不可用，请切换版本或刷新页面</p>}
      {revision && <MapViews key={revision} map={map} title={title} expanded={expanded} />}
    </section>}
    {(dialog === "create" || dialog === "replace") &&
      <MindMapSetup replace={dialog === "replace"} generate={map.generate} close={close} />}
  </>;
}
