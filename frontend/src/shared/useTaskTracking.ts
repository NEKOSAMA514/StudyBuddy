import { useCallback, useEffect, useRef, useState } from "react";
import { ReportedError, writeResultUnknown } from "../api";
import type { DocumentTask, PendingTask, Task, TaskIdReceipt, TaskLink, TaskReceipt } from "../types";
import { terminal } from "./taskStatus";

type TrackedTask = Task | DocumentTask;

// 须是该资料的精确编号；沿用编号时，未改变的旧快照不能确认新操作。
export function confirmsReceipt(ticket: PendingTask, value: TrackedTask) {
  const owner = ticket.kind === "document" ? ("document_id" in value && value.document_id) : ("video_id" in value && value.video_id);
  if (value.id !== ticket.task_id || owner !== ticket.fileId) return false;
  const before = ticket.before;
  if (before && value.id === before.id && Date.parse(value.updated_at) < Date.parse(before.updated_at)) return false;
  return !before || value.id !== before.id || !ticket.status || ticket.status === before.status
    || value.status !== before.status || value.updated_at !== before.updated_at;
}

// 再次进入时，较晚创建的其他任务仍是最新任务，不能被旧编号的迟到答复覆盖。
export function supersedesReceipt(ticket: PendingTask, latest: TrackedTask, exact: TrackedTask) {
  return latest.id !== exact.id && latest.id !== ticket.before?.id
    && Date.parse(latest.created_at) >= Date.parse(exact.created_at);
}

// 统一管理任务回执、串行读取及重连，业务 Hook 只提供请求和状态回调。
export function useTaskTracking<T extends TrackedTask>({ initial, read, onChanged, refresh, onError, onBusyChange, link }: {
  initial: T | null;
  link: TaskLink;
  read: (id: string, signal: AbortSignal) => Promise<T>;
  onChanged: (task: T) => void;
  refresh: () => Promise<unknown>;
  onError: (error: unknown) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [task, setTask] = useState(initial);
  const [receipt, setReceipt] = useState<PendingTask | null>(link.pending ?? null);
  const [busy, setBusy] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [missing, setMissing] = useState(false);
  const [revision, setRevision] = useState(0);
  const current = useRef(task);
  const accepted = useRef(receipt);
  const seen = useRef(receipt?.generation ?? 0);
  const operating = useRef(false);
  const epoch = useRef(0);
  const lifetime = useRef(new AbortController());
  const polling = useRef<AbortController | null>(null);
  const callbacks = useRef({ initial, read, onChanged, refresh, onError, onBusyChange, link });
  callbacks.current = { initial, read, onChanged, refresh, onError, onBusyChange, link };

  useEffect(() => {
    lifetime.current = new AbortController();
    return () => {
      ++epoch.current;
      lifetime.current.abort();
      polling.current?.abort();
      callbacks.current.onBusyChange(false);
    };
  }, []);

  // 操作或任务切换时递增代次，让已发出的旧读取结果失效。
  const invalidate = useCallback(() => {
    ++epoch.current;
    polling.current?.abort();
    setReconnecting(false);
    setMissing(false);
  }, []);
  // 成功回执先接管为待确认任务，不依赖紧随其后的读取是否成功。
  const adopt = useCallback((value: PendingTask) => {
    if (seen.current === value.generation) return;
    seen.current = value.generation;
    invalidate();
    accepted.current = value;
    setReceipt(value);
    setRevision(value => value + 1);
  }, [invalidate]);
  useEffect(() => { if (link.pending) adopt(link.pending); }, [link.pending, adopt]);
  const accept = useCallback((value: TaskIdReceipt) => {
    adopt(callbacks.current.link.register(value));
  }, [adopt]);

  useEffect(() => {
    if (operating.current || missing) return;
    let pending = accepted.current;
    const previous = current.current;
    const id = pending?.task_id || previous?.id;
    if (!id || !pending && previous && terminal.has(previous.status)) return;
    const controller = new AbortController();
    polling.current = controller;
    const version = epoch.current;
    let timer: ReturnType<typeof setTimeout>;
    let disconnected = false;
    const valid = () => !controller.signal.aborted && version === epoch.current;
    // 每次读取结束后再计时，断线只重读状态，不重复提交写请求。
    async function poll() {
      try {
        const exact = await callbacks.current.read(id!, controller.signal);
        if (!valid()) return;
        if (pending && !confirmsReceipt(pending, exact)) {
          setReconnecting(true); timer = setTimeout(poll, 2000); return;
        }
        const summary = callbacks.current.initial;
        const latest = pending && summary && supersedesReceipt(pending, summary, exact) ? summary : exact;
        const before = current.current;
        const confirming = !!accepted.current;
        if (pending) { callbacks.current.link.confirm(pending, latest); pending = null; }
        callbacks.current.onChanged(latest);
        current.current = latest;
        accepted.current = null;
        setReceipt(null);
        setTask(latest);
        setReconnecting(false);
        disconnected = false;
        if (latest.error && terminal.has(latest.status) && (!before || before.id !== latest.id ||
            (latest.error.error_id ? latest.error.error_id !== before.error?.error_id : !terminal.has(before.status)))) {
          callbacks.current.onError(ReportedError.fromReference(latest.error));
        }
        if (confirming || terminal.has(latest.status)) {
          void callbacks.current.refresh().catch(error => { if (valid()) callbacks.current.onError(error); });
        }
        if (latest.id !== id) setRevision(n => n + 1);
        else if (!terminal.has(latest.status)) timer = setTimeout(poll, 2000);
      } catch (error) {
        if (!valid()) return;
        if (error instanceof ReportedError && error.status === 404) {
          if (pending) callbacks.current.link.finish(pending, true);
          setMissing(true);
          callbacks.current.onError(error);
          return;
        }
        setReconnecting(true);
        if (!disconnected) callbacks.current.onError(error);
        disconnected = true;
        timer = setTimeout(poll, 5000);
      }
    }
    if (pending) void Promise.resolve().then(() => { if (valid()) return poll(); });
    else timer = setTimeout(poll, 500);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [revision, missing]);

  // 同步防重并暂停旧轮询；提交失败后继续跟踪原任务。
  async function submit(write: (signal: AbortSignal) => Promise<TaskReceipt>) {
    if (operating.current || accepted.current || missing) return false;
    operating.current = true;
    invalidate();
    const version = epoch.current;
    const signal = lifetime.current.signal;
    setBusy(true);
    callbacks.current.onBusyChange(true);
    callbacks.current.onError("");
    try {
      const value = await write(signal);
      if (signal.aborted || version !== epoch.current) return false;
      accept(value);
      return true;
    } catch (error) {
      if (signal.aborted || version !== epoch.current) return false;
      if (writeResultUnknown(error)) {
        callbacks.current.onError(new ReportedError(`暂时无法确认提交结果，正在查看最新任务；不会自动重新提交。\n${error.message}`));
        try {
          const row = await callbacks.current.link.rereadFile();
          const latest = row?.latest_task as T | undefined;
          if (!signal.aborted && version === epoch.current && latest) {
            const before = current.current;
            if (before && (latest.id === before.id ? Date.parse(latest.updated_at) < Date.parse(before.updated_at)
              : Date.parse(latest.created_at) <= Date.parse(before.created_at))) return false;
            current.current = latest;
            callbacks.current.onChanged(latest);
            setTask(latest);
            return !before || before.id !== latest.id || before.status !== latest.status || before.updated_at !== latest.updated_at;
          }
        } catch { /* 没有可靠编号，保留提示，不创建或重发任务。 */ }
      } else callbacks.current.onError(error);
      return false;
    } finally {
      operating.current = false;
      if (!signal.aborted) {
        setBusy(false);
        callbacks.current.onBusyChange(false);
        setRevision(value => value + 1);
      }
    }
  }
  return { task, receipt, busy, reconnecting, missing, submit, accept,
    retryRead: () => { invalidate(); setRevision(value => value + 1); } };
}
