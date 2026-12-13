import { FileMenu, type FileAction } from "./files/FileActions";
import { fileStatusLabel } from "./files/fileStatus";
import type { LibraryFile } from "./types";
import type { Mode, Navigate } from "./navigation";
import { clock } from "./util/time";
import { Icon } from "./Icon";

// 共用文件列表展示侧栏导航，并把文件操作和页面切换交回应用层。
export function Sidebar({
  readerSlot,
  mode,
  library,
  activeFileId,
  busy,
  navigate,
  onAction,
  onCollapse,
}: {
  readerSlot: (node: HTMLDivElement | null) => void;
  mode: Mode;
  library: LibraryFile[];
  activeFileId?: string;
  busy: boolean;
  navigate: Navigate;
  onAction: (file: LibraryFile, action: FileAction) => void;
  onCollapse: () => void;
}) {
  const pinnedFiles = library.filter((file) => file.pinned);
  const groups = [
    ...(pinnedFiles.length ? [{ label: "置顶文件", ariaLabel: "置顶文件", files: pinnedFiles }] : []),
    { label: "文件列表", ariaLabel: "侧栏文件列表", files: library.filter((file) => !file.pinned) },
  ];

  return (
    <aside className="sidebar" id="main-sidebar">
      <div className="sidebar-header">
        <a className="brand" href="/">
          Study<span>Buddy</span>
        </a>
        <button
          className="desktop-sidebar-toggle"
          aria-label="折叠侧边栏"
          title="折叠侧边栏"
          aria-expanded="true"
          aria-controls="main-sidebar"
          onClick={() => {
            onCollapse();
          }}
        >
          <Icon name="panel-left" />
        </button>
      </div>
      <a href="#" className={`mode-link ${mode === "home" ? "active" : ""}`}>
        ＋ 新的开始
      </a>
      <button
        className={`mode-link ${mode === "notes" ? "active" : ""}`}
        aria-label="资料管理"
        onClick={() => navigate("notes")}
      >
        <Icon name="panels-top-left" /> 资料管理
      </button>
      <button
        className={`mode-link ${mode === "summary" ? "active" : ""}`}
        aria-label="笔记中心"
        onClick={() => navigate("summary")}
      >
        <Icon name="notebook-pen" /> 笔记中心
      </button>
      <div className="reader-slot" ref={readerSlot} />
      <nav aria-label="已上传的文件">
        {groups.map(({ label, ariaLabel, files }) => (
          <section aria-label={ariaLabel} key={label}>
            <h2 className="history-label">
              {label} <span>{files.length}</span>
            </h2>
            {files.map((file) => {
              const status = file.latest_task?.status;
              return (
                <div
                  className={`library-row ${activeFileId === file.id ? "selected" : ""}`}
                  key={file.id}
                >
                  <a
                    href={busy ? undefined : "#summary/" + encodeURIComponent(file.id)}
                    aria-disabled={busy}
                    className={`library-item ${activeFileId === file.id ? "selected" : ""}`}
                    onClick={event => {
                      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
                      event.preventDefault();
                      if (!busy) navigate("summary", file.id);
                    }}
                  >
                    <Icon
                      name={file.kind === "document" ? "file-text" : "video"}
                      className={`file-glyph ${status || ""}`}
                    />
                    <span className="library-name">
                      <span className="library-filename">{file.filename}</span>
                      <small>
                        {file.kind === "document" ? file.format.toUpperCase() : clock(file.duration)} · {fileStatusLabel(file)}
                      </small>
                    </span>
                  </a>
                  <FileMenu
                    file={file}
                    disabled={busy}
                    onAction={(action) => onAction(file, action)}
                  />
                </div>
              );
            })}
          </section>
        ))}
      </nav>
      {!library.length && (
        <p className="library-empty">
          上传第一个文件，
          <br />
          在这里继续你的学习。
        </p>
      )}
      <div className="sidebar-bottom">
        <a className="settings-link" href="#settings">
          ⚙ 设置
        </a>
        <span className="dot" />
        本机工作台
        <p>
          视频与截图保存在本地
          <br />
          只有识别文本用于云端总结
        </p>
      </div>
    </aside>
  );
}
