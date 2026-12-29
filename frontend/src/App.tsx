import { displayTitle } from "./files/fileStatus";
import { ReaderContext } from "./notes/ReaderTools";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Health, LibraryFile, TaskReceipt } from "./types";
import { terminal } from "./shared/taskStatus";
import { usePageRoute, noteCenterLink } from "./navigation";
import { useNotifications } from "./useNotifications";
import { useFiles } from "./files/useFiles";
import { useDownloadAnalysis } from "./analysis/useDownloadAnalysis";
import { VideoDetail } from "./analysis/VideoDetail";
import { FileLibrary } from "./FileLibrary";
import { Sidebar } from "./Sidebar";
import { Brand, DeskSearch, PaperSwitch } from "./DeskTools";
import { Icon } from "./Icon";
import { NoteSearch } from "./notes/NoteSearch";
import { ModelSettingsDialog } from "./settings/ModelSettings";
import { DocumentDetail } from "./documents/DocumentDetail";

function CompletionNotice({ library, collapsed, mobileOpen }: {
  library: LibraryFile[]; collapsed: boolean; mobileOpen: boolean;
}) {
  const pending = useRef(new Set<string>());
  const [completed, setCompleted] = useState<LibraryFile | null>(null);
  useEffect(() => {
    const finished = library.find(({ latest_task: task }) =>
      task?.status === "succeeded" && pending.current.has(task.id));
    pending.current = new Set(library.flatMap(({ latest_task: task }) =>
      task && !terminal.has(task.status) ? [task.id] : []));
    if (finished && (window.matchMedia("(max-width: 700px)").matches ? !mobileOpen : collapsed)) {
      setCompleted(finished);
    }
  }, [library, collapsed, mobileOpen]);
  useEffect(() => {
    if (!completed) return;
    const timer = window.setTimeout(() => setCompleted(null), 3500);
    return () => window.clearTimeout(timer);
  }, [completed]);
  return completed && <div className="completion-notice" role="status">
    <span aria-hidden="true">✓</span>笔记已生成<strong title={completed.filename}>{displayTitle(completed)}</strong>
  </div>;
}

// 装配导航、共享文件列表和各详情页，设置覆盖层保留底下页面状态。
export function App() {
  const [searchAttempt, setSearchAttempt] = useState(0);
  const [rail, setRail] = useState<HTMLDivElement | null>(null);
  const [toolbar, setToolbar] = useState<HTMLDivElement | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      return localStorage.getItem("studybuddy-sidebar-collapsed") === "true";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(
        "studybuddy-sidebar-collapsed",
        String(sidebarCollapsed),
      );
    } catch {
      // 存储不可用时仍允许使用侧栏与主题切换。
    }
  }, [sidebarCollapsed]);
  const navigation = usePageRoute();
  const { route, settingsOpen, closeSettings } = navigation;
  const title = route.mode === "home" ? "工作台" : route.mode === "notes"
    ? route.view === "marks" ? "我的重点" : "搜索结果" : route.fileId ? "处理详情" : "资料库";
  const { onError, clearPageError, notification } = useNotifications();
  const [health, setHealth] = useState<Health | null>(null);
  const [settingsNotice, setSettingsNotice] = useState("");
  // 这里只组合全局禁用范围；具体操作与防重复提交仍归各功能模块。
  const [detailBusy, setDetailBusy] = useState(false);
  const [downloadBusy, setDownloadBusy] = useState(false);
  const [deskFile, setDeskFile] = useState<string>();
  const [uploadId, setUploadId] = useState<string | null>(() => {
    try { return sessionStorage.getItem("studybuddy-upload-result"); } catch { return null; }
  });
  function showUpload(id: string | null) {
    setUploadId(id);
    try {
      if (id) sessionStorage.setItem("studybuddy-upload-result", id);
      else sessionStorage.removeItem("studybuddy-upload-result");
    } catch { /* 存储不可用时仍显示当前卡片。 */ }
  }
  const activeFileId = route.mode === "summary" ? route.fileId : undefined;
  // 下载建任务后的回执只在应用层短期交接，详情接管或离开目标页后清除。
  const [handoff, setHandoff] = useState<{ id: string; receipt: Pick<TaskReceipt, "task_id"> } | null>(null);
  const taken = useCallback(() => setHandoff(null), []);
  useEffect(() => {
    if (handoff && activeFileId !== handoff.id) setHandoff(null);
  }, [activeFileId, handoff]);
  function navigate(
    mode: Parameters<typeof navigation.navigate>[0],
    fileId?: string,
    videoView?: import("./navigation").VideoView,
  ) {
    setSidebarOpen(false);
    setDeskFile(route.mode === "home" && mode === "summary" ? fileId : undefined);
    navigation.navigate(mode, fileId, videoView);
    window.scrollTo(0, 0);
  }
  const fromDesk = !!activeFileId && deskFile === activeFileId;
  function backToList() {
    if (route.target) location.hash = noteCenterLink(route.target.returnTo);
    else navigate(fromDesk ? "home" : "summary");
  }
  const files = useFiles({
    health,
    activeFileId,
    blocked: detailBusy || downloadBusy,
    onError,
    onUploaded: (file, receipt) => {
      if (file.kind !== "document" && !receipt) {
        showUpload(file.id);
        if (route.fileId || route.mode === "notes") navigate("home");
        return;
      }
      if (receipt) setHandoff({ id: file.id, receipt });
      navigate("summary", file.id);
    },
    onDeleted: (id) => {
      if (uploadId === id) showUpload(null);
      if (activeFileId === id) navigate("summary");
    },
  });
  const download = useDownloadAnalysis({
    blocked: files.busy || detailBusy,
    refresh: files.refresh,
    onError,
    onOpen: (video, receipt, source) => {
      if (source === "upload" && uploadId === video.id) showUpload(null);
      files.remember(video);
      setHandoff({ id: video.id, receipt });
      navigate("summary", video.id);
    },
    onBusyChange: setDownloadBusy,
    navigationKey: `${route.mode}/${route.fileId || ""}/${settingsOpen}`,
  });
  const busy = files.busy || detailBusy || downloadBusy;
  const uploaded = files.library.find(file => file.id === uploadId);
  const selectedFile = files.library.find((item) => item.id === activeFileId);
  useEffect(() => {
    clearPageError();
  }, [activeFileId, clearPageError]);
  useEffect(() => {
    const controller = new AbortController();
    api<Health>("/health", { errorPolicy: "caller", signal: controller.signal })
      .then((info) => {
        if (!controller.signal.aborted) setHealth(info);
      })
      .catch((error) => {
        if (!controller.signal.aborted) onError(error);
      });
    return () => controller.abort();
  }, [onError]);
  // 保存成功后重新读取健康摘要，是否关闭覆盖层由具体表单决定。
  function settingsSaved(close: boolean) {
    void api<Health>("/health", { errorPolicy: "caller" }).then(setHealth).catch(onError);
    if (close) {
      setSidebarOpen(false);
      closeSettings();
      setSettingsNotice(
        "默认设置已保存。开始处理前可以选择本次模型；重试保留原任务的模型选择。",
      );
    }
  }
  const retryFileList = () => { void files.refresh("silent").catch(() => {}); };
  return (
    <div
      className={`shell ${sidebarOpen ? "sidebar-open" : ""} ${sidebarCollapsed ? "sidebar-collapsed" : ""}`}
    >
      <CompletionNotice library={files.library} collapsed={sidebarCollapsed} mobileOpen={sidebarOpen} />
      {sidebarOpen && (
        <button
          className="sidebar-backdrop"
          aria-label="收起侧边栏"
          onClick={() => setSidebarOpen(false)}
        />
      )}
      <Sidebar
        readerSlot={setRail}
        mode={route.mode}
        marks={route.view === "marks"}
        query={route.query ?? route.target?.returnTo.query ?? ""}
        close={() => setSidebarOpen(false)}
        library={files.library}
        activeFileId={activeFileId}
        busy={busy}
        navigate={navigate}
        onAction={(file, action) => void files.act(file, action)}
        onCollapse={() => {
          setSidebarCollapsed(true);
          setSidebarOpen(false);
        }}
      />
      <ReaderContext.Provider value={{ rail, toolbar, file: selectedFile,
        backLabel: route.target ? route.target.returnTo.view === "marks" ? "我的重点" : "搜索结果" : fromDesk ? "工作台" : "资料库",
        closeSidebar: () => setSidebarOpen(false) }}>
      <main>
        <header className="topbar">
          <div className="topbar-left">
            <button
              className="sidebar-toggle"
              aria-label={sidebarOpen ? "折叠侧边栏" : "展开侧边栏"}
              aria-expanded={sidebarOpen}
              aria-controls="main-sidebar"
              onClick={() => setSidebarOpen((open) => !open)}
            >
              <Icon name="rail" />
            </button>
            <button className="desktop-sidebar-toggle" type="button"
              aria-label={sidebarCollapsed ? "展开侧边栏" : "折叠侧边栏"}
              aria-expanded={!sidebarCollapsed} aria-controls="main-sidebar"
              onClick={() => setSidebarCollapsed(value => !value)}><Icon name="rail" /></button>
            <span className="desk-title">{title}</span>
            <Brand />
          </div>
          <div className="reader-tools-slot" ref={setToolbar} />
          {!activeFileId && <DeskSearch query={route.view === "marks" ? "" : route.query || ""} page={route.page}
            onSubmit={() => setSearchAttempt(n => n + 1)} />}
          <PaperSwitch />
        </header>
        {settingsNotice && (
          <p role="status" className="notice">
            {settingsNotice}
          </p>
        )}
        {selectedFile && files.loadError && <p role="alert" className="notice">文件列表读取失败，请重新读取。
          <button className="secondary" disabled={files.loading} onClick={retryFileList}>重新读取</button></p>}
        {route.mode === "notes" ? (
          <NoteSearch key={searchAttempt} files={files.library} query={route.query || ""} page={route.page || 1} view={route.view || "search"} />
        ) : !route.fileId ? (
          <FileLibrary
            home={route.mode === "home"}
            navigate={navigate}
            files={files.library}
            busy={busy || !health}
            loading={files.loading}
            loadError={files.loadError}
            retryRead={retryFileList}
            uploadPercent={files.uploadPercent}
            maxUploadBytes={health?.max_upload_bytes || 5 * 1024 ** 3}
            maxDurationSeconds={health?.max_duration_seconds || 5 * 60 * 60}
            maxDocumentBytes={health?.max_document_bytes || 100 * 1024 ** 2}
            extensions={[...(health?.supported_video_extensions || []), ...(health?.supported_document_extensions || [])]}
            onUpload={(items) => void files.upload(items)}
            uploaded={uploaded?.kind !== "document" ? uploaded : undefined}
            onDismissUpload={() => showUpload(null)}
            onGenerateUpload={download.openUpload}
            onGenerateNotes={download.openDownload}
            onOpen={(id, view) => navigate("summary", id, view)}
            onAction={(file, action) => void files.act(file, action)}
          />
        ) : !selectedFile ? (
          <section className="notice">
              {files.loadError ? <><p role="alert">文件列表读取失败，请重新读取。</p><button className="secondary" disabled={files.loading} onClick={retryFileList}>重新读取</button></> :
              <p>{files.resolvingImport ? files.extractionReconnecting ? "正在重新连接，恢复文档提取记录…" : "正在恢复文档提取记录…" : files.loaded ? "文件不存在或已被删除。" : "正在读取文件…"}</p>}
            {route.target && <a href={noteCenterLink(route.target.returnTo)}>← 返回笔记中心</a>}
            <button className="text-button" onClick={() => navigate("summary")}>
              返回
            </button>
          </section>
        ) : selectedFile.kind === "document" ? (
            <>
          <DocumentDetail key={selectedFile.id} document={selectedFile} target={route.target} onBack={backToList} onError={onError}
            receipt={handoff?.id === selectedFile.id ? handoff.receipt : undefined} onTaken={taken}
            processDocument={files.processDocument} processing={files.busy} processingStage={files.importStage} processingError={files.importError}
              extractionReconnecting={files.extractionReconnecting}
            onTaskChanged={files.taskChanged} refresh={files.refresh} onBusyChange={setDetailBusy} settingsOpen={settingsOpen} />
          </>
        ) : (
          <VideoDetail
            key={selectedFile.id}
            videoView={route.videoView}
            video={selectedFile}
            receipt={handoff?.id === selectedFile.id ? handoff.receipt : undefined}
            onTaken={taken}
            target={route.target}
            health={health}
            blocked={files.busy || downloadBusy}
            uploadPercent={files.uploadPercent}
            onUpload={files.upload}
            onBack={backToList}
            onTaskChanged={files.taskChanged}
            refresh={files.refresh}
            onError={onError}
            onBusyChange={setDetailBusy}
            settingsOpen={settingsOpen}
          />
        )}
      </main>
      </ReaderContext.Provider>
      <button type="button" className="back-to-top" aria-label="回到顶端" title="回到顶端"
        onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 14 6-6 6 6" /></svg>
      </button>
      {files.dialog}
      {download.dialog}
      {settingsOpen && (
        <ModelSettingsDialog
          onClose={() => {
            setSidebarOpen(false);
            closeSettings();
          }}
          onSaved={settingsSaved}
        />
      )}
      {notification}
    </div>
  );
}
