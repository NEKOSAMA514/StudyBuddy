import type { SetupSource } from "./settings/GenerationSource";
import { useRef, useState } from "react";
import type { FileAction } from "./files/FileActions";
import { FileShelf } from "./files/FileShelf";
import { VideoDownload } from "./VideoDownload";

import { Home } from "./Home";
import { Icon } from "./Icon";
import type { Navigate, VideoView } from "./navigation";
import { formatSize } from "./util/formatSize";
import { FileCover } from "./files/FileCover";
import { inProgress } from "./files/fileStatus";
import { VideoTaskActions, VideoTaskCard, VideoTaskPreview } from "./files/VideoTaskCard";
import { videoDuration } from "./util/time";
import type { LibraryFile, Video } from "./types";

// 展示上传入口、排序后的文件和读取恢复状态，写操作由共用文件 Hook 执行。
export function FileLibrary({ home, navigate, files, busy, loading, loadError, retryRead, uploadPercent, maxUploadBytes, maxDurationSeconds, maxDocumentBytes, extensions,
  uploaded, onDismissUpload, onGenerateUpload, onUpload, onOpen, onAction, onGenerateNotes }: {
  home: boolean;
  navigate: Navigate;
  files: LibraryFile[];
  busy: boolean;
  loading: boolean;
  loadError: boolean;
  retryRead: () => void;
  uploadPercent: number | null;
  maxUploadBytes: number;
  maxDurationSeconds: number;
  maxDocumentBytes: number;
  extensions: string[];
  uploaded?: Video;
  onDismissUpload: () => void;
  onGenerateUpload: (video: Video) => void;
  onUpload: (files: FileList | null) => void;
  onOpen: (id: string, view?: VideoView) => void;
  onAction: (id: string, action: FileAction) => void;
  onGenerateNotes: (source: SetupSource) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const [dragging, setDragging] = useState(false);
  const latest = uploaded?.latest_task?.status;
  const active = !!uploaded && inProgress(uploaded);
  const completed = latest === "succeeded";
  const uploadStatus = active ? "生成中" : completed ? "已有笔记" : latest === "failed" ? "生成失败" : latest === "interrupted" ? "已中断" : latest === "paused" ? "已停止" : "已上传";
  const intake = <div className="note-intake">
      <section className={`file-upload ${dragging ? "dragging" : ""}`} aria-label="文件上传"
        onDragEnter={event => {
          if (busy || !event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          dragDepth.current += 1;
          setDragging(true);
        }}
        onDragOver={event => {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = busy ? "none" : "copy";
        }}
        onDragLeave={event => {
          event.preventDefault();
          dragDepth.current = Math.max(0, dragDepth.current - 1);
          if (!dragDepth.current) setDragging(false);
        }}
        onDrop={event => {
          event.preventDefault();
          dragDepth.current = 0;
          setDragging(false);
          if (!busy) onUpload(event.dataTransfer.files);
        }}>
        <input ref={input} type="file" accept={extensions.map(ext => `.${ext}`).join(",")} aria-label="选择本地文件" hidden disabled={busy}
          onChange={event => { onUpload(event.target.files); event.target.value = ""; }} />
        <button className="file-upload-button" type="button" disabled={busy} onClick={() => input.current?.click()}>
          <span className="intake-copy"><strong>上传文件</strong><span>选择或拖入视频、PDF、Word、PPT 等</span></span>
          <img className="entry-art" alt="" src="/upload.svg" />
          <span className="choose-file"><Icon name="upload" />
            {uploadPercent !== null ? `正在上传 ${uploadPercent}%` : "选择文件"}
          </span>
        </button>
        <small>视频最大 {Number((maxUploadBytes / 1024 ** 3).toFixed(2))} GB · 最长 {Number((maxDurationSeconds / 3600).toFixed(2))} 小时；文档最大 {Math.round(maxDocumentBytes / 1024 ** 2)} MB</small>
        {uploadPercent !== null && <progress aria-label="文件上传进度" max={100} value={uploadPercent} />}
      </section>
      <VideoDownload onGenerateNotes={onGenerateNotes} disabled={busy} />
      {uploaded && <VideoTaskCard label="本地视频上传结果" onDismiss={onDismissUpload} locked={busy}>
        <VideoTaskPreview title={uploaded.filename} cover={<FileCover file={uploaded} />}
          meta={["本地视频", videoDuration(uploaded.duration), uploaded.media_info?.container?.toUpperCase(), formatSize(uploaded.size_bytes)].filter(Boolean).join(" · ")} />
        <VideoTaskActions status={uploadStatus} disabled={busy} primaryLabel={active ? "查看进度" : completed ? "打开笔记" : latest ? "重新生成" : "生成笔记"}
          generate={() => active ? onOpen(uploaded.id, "details") : completed ? onOpen(uploaded.id) : onGenerateUpload(uploaded)}>
          {completed && <button type="button" className="secondary" disabled={busy} onClick={() => onGenerateUpload(uploaded)}>重新生成</button>}
          {latest && !active && !completed && <>
            <button type="button" className="secondary" disabled={busy} onClick={() => onOpen(uploaded.id, "details")}>查看详情</button>
            {uploaded.saved_note_id && <button type="button" className="secondary" disabled={busy} onClick={() => onOpen(uploaded.id, "saved")}>打开已有笔记</button>}
          </>}
        </VideoTaskActions>
      </VideoTaskCard>}
    </div>;
  const readError = loadError && <p className="notice" role="alert">文件列表读取失败，请重新读取。<button className="secondary" disabled={loading} onClick={retryRead}>重新读取</button></p>;
  return (
    <div className={home ? "home-screen desk-page" : "file-library desk-page"}>
      <div className="shelf-heading">
        <h1>{home ? "新建笔记" : "资料库"}</h1>
        {!home && <button type="button" className="primary" onClick={() => navigate("home")}><Icon name="add" />新建笔记</button>}
      </div>
      {!home && <FileShelf files={files} busy={busy} loading={loading} error={readError} onOpen={onOpen} onAction={onAction} />}
      {/* 固定入口的挂载位置，切换工作台和资料库时不丢下载草稿或在途回执。 */}
      {intake}
      {home && (readError || <Home files={files} busy={busy} loading={loading} navigate={navigate} />)}
    </div>
  );
}
