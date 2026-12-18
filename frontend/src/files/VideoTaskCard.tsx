import type { ReactNode } from "react";
import type { TaskStatus } from "../shared/taskStatus";
import { Icon } from "../Icon";

export function VideoTaskCard({ label, children, onDismiss, locked }: {
  label: string; children: ReactNode; onDismiss: () => void; locked?: boolean;
}) {
  return <section className="download-result" aria-label={label}>
    {children}
    <button type="button" className="download-dismiss" aria-label="关闭任务卡片" title="关闭任务卡片，不删除文件" disabled={locked} onClick={onDismiss}><Icon name="close" /></button>
  </section>;
}

export function VideoTaskPreview({ cover, title, meta, hint }: { cover?: ReactNode; title?: string; meta: string; hint?: string }) {
  return <div className="video-link-preview">
    {cover}
    <div><h3 title={title}>{title}</h3><p title={hint}>{meta}</p></div>
  </div>;
}

const generating = ["生成中", "info", "spinner"] as const;
const badges = {
  uploaded: ["已上传", "success", "check"], downloaded: ["已下载", "success", "check"],
  succeeded: ["已有笔记", "success", "check"], queued: generating, running: generating, stopping: generating,
  failed: ["生成失败", "danger", "error"], paused: ["已停止", "warning", "pause"], interrupted: ["已中断", "warning", "pause"],
} as const satisfies Record<TaskStatus | "uploaded" | "downloaded", readonly [string, string, string]>;

export function VideoTaskActions({ status, disabled, generate, primaryLabel = "生成笔记", children }: {
  status: keyof typeof badges; disabled: boolean; generate?: () => void; primaryLabel?: string; children?: ReactNode;
}) {
  const [label, tone, icon] = badges[status];
  return <div className="video-download-actions">
    <span className="video-task-badge" data-tone={tone} role="status">{icon === "check" ? <span aria-hidden="true">✓ </span> : <Icon name={icon} />}{label}</span>
    {generate && <button type="button" className="primary" disabled={disabled} onClick={generate}>{primaryLabel}</button>}
    {children}
  </div>;
}
