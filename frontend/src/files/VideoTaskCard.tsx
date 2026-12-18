import type { ReactNode } from "react";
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

export function VideoTaskActions({ status, disabled, generate, primaryLabel = "生成笔记", children }: {
  status: string; disabled: boolean; generate?: () => void; primaryLabel?: string; children?: ReactNode;
}) {
  return <div className="video-download-actions">
    <span className="download-done" role="status"><span aria-hidden="true">✓ </span>{status}</span>
    {generate && <button type="button" className="primary" disabled={disabled} onClick={generate}>{primaryLabel}</button>}
    {children}
  </div>;
}
