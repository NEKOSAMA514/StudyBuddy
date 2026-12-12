import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { clamp, useDrag } from "../notes/ReaderTools";

type Position = { right: number; top: number; width: number };

// 以右上角为基准，左下角缩放时保持右边缘不动。限制在当前视口内，始终可操作标题栏。
function fit({ right, top, width }: Position) {
  const w = document.documentElement.clientWidth;
  const h = window.innerHeight;
  const header = w <= 700 ? 64 : 80;
  const max = Math.min(w - 16, 1080, Math.max(260, (h - header - 96) * 16 / 9));
  width = clamp(width, Math.min(260, max), max);
  return { width, right: clamp(right, 8, w - width - 8), top: clamp(top, header, h - 90 - width * 9 / 16) };
}

export function PlayerPanel({ floating, open, onClose, filename, duration, children }: {
  floating: boolean; open: boolean; onClose: () => void; filename: string; duration: string; children: ReactNode;
}) {
  const [box, setBox] = useState(() => fit({
    right: 16, top: 88, width: clamp(Math.round(window.innerWidth * .24), 280, 400),
  }));
  const panel = useRef<HTMLElement>(null);
  const move = useDrag(() => (dx, dy) => setBox(fit({ ...box, right: box.right - dx, top: box.top + dy })));
  const zoom = (amount: number) => setBox(fit({ ...box, width: box.width + amount }));
  const resize = useDrag(() => (dx, dy) => zoom(Math.abs(dx) >= Math.abs(dy) ? -dx : dy * 16 / 9));
  useLayoutEffect(() => {
    if (!floating || !open) return;
    const update = () => setBox(fit);
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [floating, open]);
  // 同时打开字幕时，给右侧资料留出播放器所在的空间。
  useLayoutEffect(() => {
    const node = panel.current;
    const workspace = node?.closest<HTMLElement>(".workspace");
    if (!floating || !open || !node || !workspace) return;
    const update = () => {
      const bounds = node.getBoundingClientRect();
      const aside = workspace.querySelector(".reader-aside");
      const overlaps = aside && bounds.right > aside.getBoundingClientRect().left && bounds.top < window.innerHeight / 2;
      workspace.style.setProperty("--source-top", overlaps ? bounds.bottom + 8 + "px" : "80px");
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(node);
    const aside = workspace.querySelector(".reader-aside");
    if (aside) observer.observe(aside);
    return () => { observer.disconnect(); workspace.style.removeProperty("--source-top"); };
  });
  return <section ref={panel} className={"panel player-panel" + (floating ? " floating-player" : "")}
    hidden={floating && !open} style={floating ? box : undefined} aria-label="视频播放器"
    onKeyDown={e => { if (floating && e.key === "Escape") onClose(); }}>
    {floating ? <header className="player-grip">
      <button className="player-drag" aria-label="移动播放器" title="拖动或使用方向键移动播放器" {...move}
        onKeyDown={e => {
          if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
          e.preventDefault();
          setBox(fit({ ...box, right: box.right + (e.key === "ArrowLeft" ? 20 : e.key === "ArrowRight" ? -20 : 0),
            top: box.top + (e.key === "ArrowUp" ? -20 : e.key === "ArrowDown" ? 20 : 0) }));
        }}>⠿　{filename}</button>
      <button aria-label="缩小播放器" onClick={() => zoom(-80)}>−</button>
      <button aria-label="放大播放器" onClick={() => zoom(80)}>＋</button>
      <button aria-label="关闭播放器" onClick={onClose}>×</button>
    </header> : <div className="panel-header"><h2>{filename}</h2><span>{duration}</span></div>}
    {children}
    {floating && <span className="player-resize" title="拖动调整播放器大小" {...resize} />}
  </section>;
}
