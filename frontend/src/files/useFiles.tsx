import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorText, ReportedError, type ErrorReference, type RequestErrorPolicy } from "../api";
import type { DocumentExtraction, DocumentFile, DocumentTask, Health, LibraryFile, Task, TaskReceipt, Video } from "../types";
import { notifyInfo, notifySuccess } from "../notifications";
import { terminal } from "../shared/taskStatus";
import { FileEditDialog, type FileAction } from "./FileActions";
import { uploadFile } from "./upload";
import { useDocumentImport } from "../documents/useDocumentImport";

// 置顶优先，其后按最近任务动态排序，普通读取不会改变文件顺序依据。
function orderFiles(files: LibraryFile[]) {
  return files.sort(
    (a, b) =>
      Number(!!b.pinned) - Number(!!a.pinned) ||
      Date.parse(b.latest_task?.updated_at || b.created_at) -
        Date.parse(a.latest_task?.updated_at || a.created_at) ||
      Date.parse(b.created_at) - Date.parse(a.created_at) ||
      a.id.localeCompare(b.id),
  );
}

function sameFile(a: LibraryFile, b: LibraryFile) {
  return a.id === b.id && (a.kind ?? "video") === (b.kind ?? "video");
}

function withTask(file: LibraryFile, task: Task | DocumentTask): LibraryFile {
  if (file.kind === "document") return "document_id" in task && task.document_id === file.id ? { ...file, latest_task: task } : file;
  return "video_id" in task && task.video_id === file.id ? { ...file, latest_task: task } : file;
}

export function useFiles({
  health,
  activeFileId,
  blocked,
  onUploaded,
  onDeleted,
  onError,
}: {
  health: Health | null;
  activeFileId?: string;
  blocked: boolean;
  onUploaded: (file: LibraryFile, receipt?: Pick<TaskReceipt, "task_id">) => void;
  onDeleted: (id: string) => void;
  onError: (error: unknown) => void;
}) {
  const [library, setLibrary] = useState<LibraryFile[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uploadPercent, setUploadPercent] = useState<number | null>(null);
  const [edit, setEdit] = useState<{
    file: LibraryFile;
    action: "rename" | "delete";
  } | null>(null);
  const inFlight = useRef(false);
  const active = useRef(activeFileId);
  const trackedTask = useRef<Task | DocumentTask | null>(null);
  if (active.current !== activeFileId) {
    active.current = activeFileId;
    trackedTask.current = null;
  }
  const refreshSequence = useRef(0);
  const reads = useRef<Promise<unknown>>(Promise.resolve());
  const mounted = useRef(false);
  const lifetime = useRef(new AbortController());
  useEffect(() => {
    lifetime.current = new AbortController();
    mounted.current = true;
    return () => {
      mounted.current = false;
      lifetime.current.abort();
      ++refreshSequence.current;
    };
  }, []);

  // 所有列表读取进入同一串行队列，普通轮询排队时不作废当前响应。
  const readFiles = useCallback((errorPolicy: RequestErrorPolicy = "caller") => {
    const sequence = refreshSequence.current;
    const request = reads.current.catch(() => {}).then(async () => {
      if (!mounted.current) return [];
      setLoading(true);
      try {
        const signal = lifetime.current.signal;
        const results = await Promise.allSettled([api<Video[]>("/videos", { errorPolicy, signal }), api<DocumentFile[]>("/documents", { errorPolicy, signal })]);
        const [videos, documents] = results.map(result => {
          if (result.status === "rejected") throw result.reason;
          return result.value;
        });
        const entries: LibraryFile[] = [...videos, ...documents];
        if (mounted.current && sequence === refreshSequence.current) {
          // 详情的任务快照单向同步列表；列表请求不能让正在跟踪的任务倒退。
          const snapshot = trackedTask.current;
          setLibrary(
            orderFiles(
              entries.map((file) =>
                file.id === active.current && snapshot
                  ? withTask(file, snapshot)
                  : file,
              ),
            ),
          );
          setLoaded(true);
          setLoadError(false);
        }
        return entries;
      } catch (error) {
        if (mounted.current && sequence === refreshSequence.current) setLoadError(true);
        throw error;
      } finally {
        if (mounted.current && sequence === refreshSequence.current) setLoading(false);
      }
    });
    reads.current = request;
    return request;
  }, []);
  const refresh = useCallback((errorPolicy: RequestErrorPolicy = "caller") => {
    // 显式刷新使操作前的读取失效；普通轮询只排队，不作废当前响应。
    ++refreshSequence.current;
    return readFiles(errorPolicy);
  }, [readFiles]);
  const taskChanged = useCallback((task: Task | DocumentTask) => {
    trackedTask.current = task;
    setLibrary((files) =>
      orderFiles(
        files.map((file) =>
          withTask(file, task),
        ),
      ),
    );
  }, []);
  useEffect(() => {
    void readFiles().catch(onError);
  }, [readFiles, onError]);
  const backgroundProcessing = library.some(
    (file) =>
      file.id !== activeFileId &&
      (file.latest_task && !terminal.has(file.latest_task.status) || file.kind === "document" &&
        file.extraction && ["queued", "running"].includes(file.extraction.status)),
  );
  useEffect(() => {
    if (!backgroundProcessing) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try { await readFiles("silent"); } catch { /* 保留上次成功列表，并显示手动重读入口。 */ }
      if (!stopped) timer = setTimeout(poll, 2000);
    }
    timer = setTimeout(poll, 2000);
    return () => { stopped = true; clearTimeout(timer); };
  }, [backgroundProcessing, readFiles, onError]);

  // 上传、提取和文件写操作共用同步防重入口，避免一次渲染内重复提交。
  const beginOperation = useCallback(() => {
    if (blocked || inFlight.current) return false;
    inFlight.current = true;
    setBusy(true);
    return true;
  }, [blocked]);
  const endOperation = useCallback(() => { inFlight.current = false; setBusy(false); }, []);
  const extractionChanged = useCallback((id: string, extraction: DocumentExtraction) => {
    setLibrary(files => files.map(file => file.kind === "document" && file.id === id ? { ...file, extraction } : file));
  }, []);
  const readImportFiles = useCallback(() => readFiles("silent"), [readFiles]);
  const importing = useDocumentImport({ targetId: activeFileId, target: library.find(file => file.id === activeFileId),
    allowMissingRecovery: loaded && !loadError, readFiles: readImportFiles, refresh, beginOperation, endOperation,
    onState: extractionChanged, onReady: onUploaded, onError });

  const remember = useCallback((file: LibraryFile) => {
    // 去重回执不更新已存资料；保留列表和详情获得的任务、提取状态及笔记标题。
    setLibrary(files => files.some(item => sameFile(item, file)) ? files : orderFiles([...files, file]));
  }, []);
  const reread = () => { void refresh("silent").catch(() => {}); }; // loadError 提供只读恢复入口。
  async function writeFailed(error: unknown, reconcile?: (files: LibraryFile[]) => void) {
    if (error instanceof ReportedError && (error.status === undefined || error.status < 300 || error.status >= 500)) {
      onError(new ReportedError(`未能确认操作结果，正在重新读取资料列表；不会自动重新提交。\n${error.message}`));
      try { const entries = await refresh("silent"); reconcile?.(entries); } catch { /* 保留未知状态及只读重试。 */ }
    } else onError(error);
  }

  // 校验单个文件后上传并刷新列表，文档只保存原件，提取由详情页发起。
  async function upload(files: FileList | null) {
    if (blocked || inFlight.current || !files?.length) return;
    if (files.length !== 1) {
      onError(new ReportedError("请一次选择一个文件。"));
      return;
    }
    const file = files[0];
    const extension = file.name.split(".").pop()!.toLowerCase();
    const document = (health?.supported_document_extensions || []).includes(extension);
    if (!document && !(health?.supported_video_extensions || []).includes(extension)) {
      onError(new ReportedError("请选择支持的视频或文档文件。"));
      return;
    }
    if (health && file.size > (document ? health.max_document_bytes || health.max_upload_bytes : health.max_upload_bytes)) {
      onError(new ReportedError("文件超过大小限制，请选择更小的文件。"));
      return;
    }
    if (!beginOperation()) return;
    onError("");
    setUploadPercent(0);
    try {
      const uploaded = await uploadFile(file, setUploadPercent, document);
      if (!uploaded?.id) throw new ReportedError("上传响应缺少资料编号。");
      remember(uploaded);
      reread();
      onUploaded(uploaded);
      importing.uploaded();
    } catch (error) {
      await writeFailed(error);
    } finally {
      endOperation();
      setUploadPercent(null);
    }
  }

  // 统一执行重命名、置顶和删除，写入后显式刷新以隔离操作前的读取。
  async function act(file: LibraryFile, action: FileAction, name?: string) {
    if (blocked || inFlight.current) return;
    if (action !== "pin" && name === undefined) {
      onError("");
      setEdit({ file, action });
      return;
    }
    if (!beginOperation()) return;
    onError("");
    const endpoint = `/${file.kind === "document" ? "documents" : "videos"}/${file.id}`;
    try {
      if (action === "delete") {
        const removed = await api<{ deleted: boolean; warning?: ErrorReference }>(endpoint,
          { method: "DELETE", errorPolicy: "caller" });
        if (removed?.deleted !== true) throw new ReportedError("未收到删除确认。");
        setLibrary(files => files.filter(item => !sameFile(item, file)));
        if (active.current === file.id) trackedTask.current = null;
        reread();
        setEdit(null);
        onDeleted(file.id);
        if (removed.warning) notifyInfo(errorText(removed.warning));
        else notifySuccess("资料已删除。");
      } else {
        const result = await api<LibraryFile>(endpoint, {
          method: "PATCH", errorPolicy: "caller",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(action === "pin" ? { pinned: !file.pinned } : { filename: name }),
        });
        if (!result || result.id !== file.id || (action === "pin"
            ? typeof result.pinned !== "boolean" : typeof result.filename !== "string"))
          throw new ReportedError("未收到资料变更确认。");
        const confirmed = action === "pin" ? { pinned: result.pinned! } : { filename: result.filename };
        setLibrary(files => orderFiles(files.map(item => sameFile(item, file) ? { ...item, ...confirmed } : item)));
        reread();
        setEdit(null);
      }
    } catch (error) {
      await writeFailed(error, entries => {
        const found = entries.find(item => sameFile(item, file));
        if (action === "delete" && !found) { setEdit(null); onDeleted(file.id); }
        if (action === "rename" && found?.filename === name) setEdit(null);
      });
    } finally {
      endOperation();
    }
  }
  return {
    remember,
    library,
    loaded,
    loading,
    loadError,
    busy,
    uploadPercent,
    refresh,
    taskChanged,
    upload,
    act,
    processDocument: importing.processDocument,
    importStage: importing.importStage,
    importError: importing.importError,
    extractionReconnecting: importing.extractionReconnecting,
    resolvingImport: importing.resolvingImport,
    dialog: edit && (
      <FileEditDialog
        key={`${edit.file.id}-${edit.action}`}
        file={edit.file}
        action={edit.action}
        busy={busy || blocked}
        onClose={() => setEdit(null)}
        onConfirm={(name) => act(edit.file, edit.action, name)}
      />
    ),
  };
}
