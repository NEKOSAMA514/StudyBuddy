import { useLayoutEffect, useId, useRef, type ReactNode } from "react";

// 头部和操作区不滚动，内容与能否提交由各生成入口决定。
export function GenerationSetupDialog({ title, children, busy, submitLabel = "生成笔记", busyLabel = "正在提交…", canSubmit, onSubmit, onClose, onSettings }: {
  title: string;
  children: ReactNode;
  submitLabel?: string;
  busyLabel?: string;
  busy: boolean;
  canSubmit: boolean;
  onSubmit: () => void;
  onClose: () => void;
  onSettings: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useLayoutEffect(() => {
    const dialog = ref.current!;
    const opener = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);

  return <dialog ref={ref} className="settings-dialog generation-setup" aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <header className="generation-head">
      <img src="/generation-notebook.svg" alt="" className="generation-art" />
      <h1 id={titleId}>{title}</h1>
      <button className="dialog-close" type="button" aria-label="关闭确认页" disabled={busy} onClick={onClose}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15" /></svg>
      </button>
    </header>
    <form className="generation-form" onSubmit={event => {
      event.preventDefault();
      if (!busy && canSubmit) onSubmit();
    }}>
      <div className="generation-body">{children}</div>
      <div className="generation-actions">
        <button type="button" className="text-button" disabled={busy} onClick={onSettings}>模型设置</button>
        <button type="button" className="secondary" disabled={busy} onClick={onClose}>取消</button>
        <button type="submit" className="primary" disabled={busy || !canSubmit}>
          {busy ? busyLabel : submitLabel}
        </button>
      </div>
    </form>
  </dialog>;
}
