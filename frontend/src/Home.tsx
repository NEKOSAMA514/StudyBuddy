import type { Navigate } from "./navigation";
import { Icon } from "./Icon";
import { FileCover } from "./files/FileCover";
import { fileStatusLabel, inProgress } from "./files/fileStatus";
import type { LibraryFile } from "./types";
import { clock } from "./util/time";

// 只复用已有文件摘要；首页不为每份资料预读笔记或重新启动任务。
export function Home({ files, busy, loading, navigate }: {
  files: LibraryFile[]; busy: boolean; loading: boolean; navigate: Navigate;
}) {
  const active = files.filter(inProgress);
  const ready = files.filter(file => file.latest_task?.notes_state === "ready");
  const recent = (ready.length ? ready : files.filter(file => !inProgress(file)))
    .sort((a, b) => Date.parse(b.latest_task?.updated_at || b.created_at) -
      Date.parse(a.latest_task?.updated_at || a.created_at)).slice(0, 4);
  return <>
    {!!active.length && <section aria-label="处理中" className="active-files">
      {active.slice(0, 3).map(file =>
        <button key={file.id} type="button" disabled={busy} onClick={() => navigate("summary", file.id)}>
          <Icon name={file.kind === "document" ? "file-text" : "video"} />
          <span>{file.filename}</span>
          <small>{fileStatusLabel(file)}</small>
          <Icon name="chev" />
        </button>)}
      {active.length > 3 && <button onClick={() => navigate("summary")}>还有 {active.length - 3} 项，查看全部</button>}
    </section>}
    <section className="recents">
      <div className="recent-header">
        <h2>{!ready.length && recent.length ? "已导入" : "最近笔记"}</h2>
        <button type="button" onClick={() => navigate("summary")}>资料库 <Icon name="chev" /></button>
      </div>
      {!recent.length && <p role="status">{loading ? "正在读取文件…" : "生成的笔记会出现在这里。"}</p>}
      <div className="recent-grid">{recent.map(file => {
        const task = file.latest_task;
        const kind = file.kind === "document" ? file.format.toUpperCase() : "视频";
        const detail = file.kind === "document" ? (file.extracted === false ? "原件已保存" : file.unit_count + " 个内容块") : clock(file.duration);
        return <button key={file.id} type="button" disabled={busy} className="recent-entry"
          onClick={() => navigate("summary", file.id)} title={file.filename}>
          <FileCover id={file.id} name={file.filename} video={file.kind !== "document"} />
          <span className="recent-copy">
            <small>{kind} · {task?.note_style ? task.note_style === "concise" ? "简洁笔记" : "详尽笔记" : fileStatusLabel(file)}</small>
            <strong>{file.filename}</strong>
            <span>{detail} · {new Date(task?.updated_at || file.created_at).toLocaleDateString("zh-CN")}</span>
          </span>
        </button>;
      })}</div>
    </section>
  </>;
}
