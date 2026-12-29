import { FileMenu, type FileAction } from "./files/FileActions";
import { displayTitle, fileStatusLabel } from "./files/fileStatus";
import type { LibraryFile } from "./types";
import type { Mode, Navigate } from "./navigation";
import { clock } from "./util/time";
import { Icon } from "./Icon";
import { Brand } from "./DeskTools";
import { noteCenterLink } from "./navigation";

// 共用文件列表展示侧栏导航，并把文件操作和页面切换交回应用层。
export function Sidebar({
  readerSlot,
  mode,
  marks,
  query,
  close,
  library,
  activeFileId,
  busy,
  navigate,
  onAction,
  onCollapse,
}: {
  readerSlot: (node: HTMLDivElement | null) => void;
  mode: Mode;
  marks: boolean;
  query: string;
  close: () => void;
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
        <Brand onClick={close} />
        <button type="button" className="desktop-sidebar-toggle"
          aria-label="折叠侧边栏" aria-expanded="true" aria-controls="main-sidebar"
          onClick={onCollapse}><Icon name="close" /></button>
      </div>
      <button className={`mode-link ${mode === "home" ? "active" : ""}`}
        aria-current={mode === "home" ? "page" : undefined} onClick={() => navigate("home")}>
        <Icon name="desk" /> 工作台
      </button>
      <button className={`mode-link ${mode === "summary" ? "active" : ""}`}
        aria-current={mode === "summary" ? "page" : undefined} onClick={() => navigate("summary")}>
        <Icon name="folder" /> 资料库
      </button>
      <a className={`mode-link ${marks ? "active" : ""}`} aria-current={marks ? "page" : undefined}
        href={noteCenterLink({ query, page: 1, view: "marks" })} onClick={() => { close(); window.scrollTo(0, 0); }}>
        <Icon name="star" /> 我的重点
      </a>
      <div className="reader-slot" ref={readerSlot} />
      <nav aria-label="已上传的文件">
        {groups.map(({ label, ariaLabel, files }) => (
          <section aria-label={ariaLabel} key={label}>
            <h2 className="history-label">
              {label} <span>{files.length}</span>
            </h2>
            {files.map((file) => {
              const status = file.latest_task?.status;
              const title = displayTitle(file);
              return (
                <div
                  className={`library-row ${activeFileId === file.id ? "selected" : ""}`}
                  key={`${file.kind ?? "video"}:${file.id}`}
                >
                  <a
                    href={busy ? undefined : "#summary/" + encodeURIComponent(file.id)}
                    title={title === file.filename ? title : `${title}\n${file.filename}`}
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
                      <span className="library-filename">{title}</span>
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
        <a className="settings-link" href="#settings" aria-label="设置">
          <Icon name="gear" /> 设置
        </a>
        <span><span className="dot" /> 本机工作台</span>
      </div>
    </aside>
  );
}
