import { createContext, useContext, useId, useLayoutEffect, useRef, useState, type ReactNode, type PointerEvent, type CSSProperties } from "react";
import { Icon } from "../Icon";
import type { LibraryFile } from "../types";
import { createPortal } from "react-dom";

export const ReaderContext = createContext<{
  rail: HTMLDivElement | null;
  toolbar: HTMLDivElement | null;
  file?: LibraryFile;
  backLabel: string;
  closeSidebar: () => void;
}>({ rail: null, toolbar: null, backLabel: "资料库", closeSidebar: () => {} });

export const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(n, max));

// 捕获指针，拖出手柄后仍能连续调整；触屏取消或放开时浏览器会自动释放。
export function useDrag(start: () => (dx: number, dy: number) => void) {
  const drag = useRef<{ x: number; y: number; move: ReturnType<typeof start> } | null>(null);
  return {
    onPointerDown(event: PointerEvent<HTMLElement>) {
      if (event.button !== 0 || !event.isPrimary) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      drag.current = { x: event.clientX, y: event.clientY, move: start() };
    },
    onPointerMove(event: PointerEvent<HTMLElement>) {
      const d = drag.current;
      if (d && event.currentTarget.hasPointerCapture(event.pointerId)) d.move(event.clientX - d.x, event.clientY - d.y);
    },
    onLostPointerCapture() { drag.current = null; },
  };
}

function usePreference(key: string, initial: number, min: number, max: number) {
  const storageKey = "studybuddy-reader-" + key;
  const [value, set] = useState(() => {
    try {
      const n = Number(localStorage.getItem(storageKey) ?? initial);
      return Number.isFinite(n) ? clamp(n, min, max) : initial;
    } catch { return initial; }
  });
  return [value, (n: number) => {
    const next = clamp(n, min, max);
    set(next);
    try { localStorage.setItem(storageKey, String(next)); } catch { /* 隐私模式下只在本次阅读生效。 */ }
  }] as const;
}

// 左侧调整主网格，右侧只改变覆盖层自身，避免挤压笔记。
export function PanelResize({ side }: { side: "left" | "right" }) {
  const left = side === "left";
  const min = left ? 250 : 320;
  const max = left ? 460 : 800;
  const [width, setWidth] = usePreference(side, left ? 256 : 440, min, max);
  const handle = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const container = handle.current?.closest<HTMLElement>(left ? ".shell" : ".reader-aside");
    container?.style.setProperty("--panel-width", width + "px");
    return () => { container?.style.removeProperty("--panel-width"); };
  }, [width, left]);
  const drag = useDrag(() => {
    const initial = handle.current!.closest(left ? ".sidebar" : ".reader-aside")!.clientWidth;
    return dx => setWidth(Math.min(window.innerWidth * (left ? .4 : .9), initial + (left ? dx : -dx)));
  });
  return <div className="reader-resize" ref={handle} role="separator" tabIndex={0} aria-orientation="vertical"
    aria-label={left ? "调整侧栏宽度" : "调整资料宽度"} aria-valuemin={min} aria-valuemax={max} aria-valuenow={width}
    {...drag} onKeyDown={event => {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      event.preventDefault();
      const increase = left ? event.key === "ArrowRight" : event.key === "ArrowLeft";
      setWidth(width + (increase ? 16 : -16));
    }} />;
}

export function ReaderAside({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  return <aside className="reader-aside" aria-label={title} onKeyDown={event => {
    if (event.key === "Escape") onClose();
  }}>
    <PanelResize side="right" />
    <header><strong>{title}</strong><button aria-label="关闭资料面板" onClick={onClose}>×</button></header>
    <div className="reader-aside-body">{children}</div>
  </aside>;
}

// CSS 变量直接随笔记面板挂载，刷新页面或切换版本时首屏就采用保存的偏好。
export function useReadingPreferences() {
  const [size, font] = usePreference("size", 17, 14, 24);
  const [height, spacing] = usePreference("spacing", 1.9, 1.5, 2.4);
  const [width, measure] = usePreference("width", 42, 30, 58);
  const style = {
    "--reader-size": size + "px",
    "--reader-spacing": height,
    "--reader-width": width,
  } as CSSProperties;
  const settings = <>
      <strong>阅读设置</strong>
      <label>字号<input type="range" min="14" max="24" value={size} onChange={e => font(e.target.valueAsNumber)} /><output>{size}px</output></label>
      <label>行距<input type="range" min="1.5" max="2.4" step=".1" value={height} onChange={e => spacing(e.target.valueAsNumber)} /><output>{height.toFixed(1)}</output></label>
      <label>行宽<input type="range" min="30" max="58" value={width} onChange={e => measure(e.target.valueAsNumber)} /><output>{width} 字</output></label>
      <button onClick={() => { font(17); spacing(1.9); measure(42); }}>恢复默认</button>
  </>;
  return { style, settings };
}

export function ReaderToolbar({ noteTitle, tools, shortcuts, menu, settings, onBack }: {
  noteTitle?: string; tools: ReactNode; shortcuts: ReactNode; menu: ReactNode; settings: ReactNode; onBack: () => void;
}) {
  const { toolbar, file, backLabel } = useContext(ReaderContext);
  const filename = file?.filename || "";
  const formatId = useId();
  const menuId = useId();
  if (!toolbar) return null;
  return createPortal(<div className="reader-toolbar">
    <button type="button" className="detail-back" aria-label="返回" title={"返回" + backLabel} onClick={onBack}>
      <Icon name="back" /><span>{backLabel}</span>
    </button>
    <span className="reader-filename" title={filename}>{noteTitle || filename}</span>
    {shortcuts}
    {tools}
    <button type="button" className="format-button" aria-label="阅读设置" title="阅读设置" popoverTarget={formatId}>Aa</button>
    <div id={formatId} className="reader-popover reader-settings" popover="auto">
      {settings}
    </div>
    <button type="button" aria-label="版本与导出" title="版本与导出" popoverTarget={menuId}>⋯</button>
    <div id={menuId} className="reader-popover reader-menu" popover="auto"
      onClick={e => { if ((e.target as Element).closest("a,button")) e.currentTarget.hidePopover(); }}>
      {menu}
    </div>
  </div>, toolbar);
}
