import { useState, type ReactNode } from "react";
import type { LibraryFile } from "../types";
import { FileMenu, type FileAction } from "./FileActions";
import { FileCover } from "./FileCover";
import { fileStatusLabel, inProgress } from "./fileStatus";

function hasOpenTask(file: LibraryFile) {
  if (file.latest_task) return file.latest_task.status !== "succeeded";
  return file.kind === "document" && !!file.extraction && !file.extracted && file.extraction.status !== "done";
}

const views = [
  { label: "全部", match: () => true },
  { label: "视频", match: (file: LibraryFile) => file.kind !== "document" },
  { label: "文档", match: (file: LibraryFile) => file.kind === "document" },
  { label: "待生成", match: (file: LibraryFile) => !file.latest_task && !hasOpenTask(file) },
  { label: "任务", match: hasOpenTask },
];

function FileInfo({ file }: { file: LibraryFile }) {
  const format = file.kind === "document" ? file.format.toUpperCase() : file.media_info?.container?.toUpperCase() || "MP4";
  const size = file.size_bytes >= 1048576 ? `${(file.size_bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(file.size_bytes / 1024))} KB`;
  const date = new Date(file.created_at);
  return <span className="file-info">
    {format} · {size} · <time dateTime={file.created_at} title={date.toLocaleString("zh-CN")}>{date.toLocaleDateString("zh-CN")}</time>
  </span>;
}

// 仅筛选本地已读取的完整列表，不重新排序或改变处理状态。
export function FileShelf({ files, busy, loading, error, onOpen, onAction }: {
  files: LibraryFile[];
  busy: boolean;
  loading: boolean;
  error: ReactNode;
  onOpen: (id: string) => void;
  onAction: (id: string, action: FileAction) => void;
}) {
  const [view, setView] = useState(views[0]);
  const shown = files.filter(view.match);
  return <section className="file-list" aria-label="文件列表">
    <div className="shelf-meta">
      <div role="group" aria-label="筛选资料" className="shelf-filters">
        {views.map(item => <button key={item.label} type="button" aria-pressed={item === view}
          onClick={() => setView(item)}>{item.label}</button>)}
      </div>
      <span role="status">{shown.length} 份</span>
    </div>
    {error}
    <table>
      <colgroup><col /><col /><col /><col /></colgroup>
      <thead><tr><th scope="col">名称及文件信息</th><th scope="col">状态</th><th scope="col">打开</th><th scope="col">管理</th></tr></thead>
      <tbody>{shown.map(file => {
        const open = () => onOpen(file.id);
        const hasNotes = file.latest_task?.notes_state === "ready" || file.latest_task?.status === "succeeded";
        return <tr key={file.id}>
          <td>
            <div className="shelf-entry">
              <FileCover id={file.id} name={file.filename} video={file.kind !== "document"} />
              <div>
                <button type="button" className="file-name" title={file.filename} disabled={busy} onClick={open}>
                  {file.pinned && <span className="file-pin">置顶</span>}{file.filename}
                </button>
                <FileInfo file={file} />
              </div>
            </div>
          </td>
          <td><span className={`status-pill ${file.latest_task?.status || ""}`}>{fileStatusLabel(file)}</span></td>
          <td><button type="button" className="shelf-action" disabled={busy} onClick={open}>
            {hasNotes ? "打开笔记" : inProgress(file) ? "查看进度" : "查看详情"}
          </button></td>
          <td><FileMenu file={file} disabled={busy} onAction={action => onAction(file.id, action)} /></td>
        </tr>;
      })}</tbody>
    </table>
    {!shown.length && !error && <p className="file-list-empty">{loading ? "正在读取文件…" :
      !files.length ? "还没有文件，上传第一份资料开始整理。" : `没有「${view.label}」中的资料。`}</p>}
  </section>;
}
