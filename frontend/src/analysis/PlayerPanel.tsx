import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { clamp, useDrag } from "../notes/ReaderTools";

type PlayerMode = "closed" | "native" | "page";

function exitPictureInPicture(video: HTMLVideoElement) {
  if (document.pictureInPictureElement === video) {
    void document.exitPictureInPicture().catch(() => { /* 浏览器可能已同时关闭窗口。 */ });
  }
}

// 复用同一视频，原生画中画的开关也可能来自浏览器自身的控件。
export function useReaderPlayer(inReader: boolean) {
  const player = useRef<HTMLVideoElement>(null);
  const [mode, setMode] = useState<PlayerMode>("closed");
  const pending = useRef<Promise<PictureInPictureWindow> | null>(null);
  useEffect(() => {
    const video = player.current;
    if (!inReader || !video) return;
    const enter = () => setMode("native");
    const leave = () => {
      video.pause();
      setMode("closed");
    };
    if (document.pictureInPictureElement === video) enter();
    else setMode(video.paused ? "closed" : "page");
    video.addEventListener("enterpictureinpicture", enter);
    video.addEventListener("leavepictureinpicture", leave);
    return () => {
      video.removeEventListener("enterpictureinpicture", enter);
      video.removeEventListener("leavepictureinpicture", leave);
      pending.current = null;
      exitPictureInPicture(video);
    };
  }, [inReader]);

  async function openPlayer() {
    const video = player.current;
    if (!video || pending.current || mode !== "closed" || document.pictureInPictureElement === video) return;
    if (!document.pictureInPictureEnabled || !video.requestPictureInPicture || !video.videoWidth) {
      setMode("page");
      return;
    }
    // 直接在用户点击事件中发起请求，避免丢失浏览器要求的用户激活状态。
    const request = video.requestPictureInPicture();
    pending.current = request;
    try {
      await request;
      if (pending.current !== request) exitPictureInPicture(video);
    } catch {
      if (pending.current === request) setMode("page");
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }

  function closePlayer() {
    const video = player.current;
    pending.current = null;
    if (video) {
      video.pause();
      exitPictureInPicture(video);
    }
    setMode("closed");
  }
  return { player, mode, openPlayer, closePlayer };
}

type Position = { right: number; top: number; width: number };

// 仅在原生画中画不可用时使用页内窗口。按解码后的宽高比约束尺寸，允许拖到页头上方。
function fit({ right, top, width }: Position, ratio: number) {
  const w = document.documentElement.clientWidth;
  const h = window.innerHeight;
  const max = Math.min(w, h * ratio);
  width = clamp(width, Math.min(220, max), max);
  return { width, right: clamp(right, 0, w - width), top: clamp(top, 0, h - width / ratio) };
}

export function PlayerPanel({ floating, open, onClose, filename, duration, children }: {
  floating: boolean; open: boolean; onClose: () => void; filename: string; duration: string; children: ReactNode;
}) {
  const [box, setBox] = useState(() => ({
    right: 16, top: 88, width: clamp(Math.round(window.innerWidth * .24), 280, 400),
  }));
  const panel = useRef<HTMLElement>(null);
  const ratio = useRef(2);
  const move = useDrag(() => (dx, dy) => setBox(fit({ ...box, right: box.right - dx, top: box.top + dy }, ratio.current)));
  const zoom = (amount: number) => setBox(fit({ ...box, width: box.width + amount }, ratio.current));
  const resize = useDrag(() => (dx, dy) => zoom(Math.abs(dx) >= Math.abs(dy) ? -dx : dy * ratio.current));
  useLayoutEffect(() => {
    const video = panel.current?.querySelector("video");
    if (!floating || !open || !video) return;
    const update = () => {
      if (video.videoWidth && video.videoHeight) ratio.current = video.videoWidth / video.videoHeight;
      setBox(current => fit(current, ratio.current));
    };
    update();
    video.addEventListener("resize", update);
    window.addEventListener("resize", update);
    return () => {
      video.removeEventListener("resize", update);
      window.removeEventListener("resize", update);
    };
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
    {!floating && <div className="panel-header"><h2>{filename}</h2><span>{duration}</span></div>}
    {children}
    {floating && open && <>
      <button className="player-drag" aria-label="移动播放器" title="拖动或用方向键移动，按加减键缩放" {...move}
        onKeyDown={e => {
          if (e.key === "+" || e.key === "=") return zoom(60);
          if (e.key === "-") return zoom(-60);
          if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
          e.preventDefault();
          setBox(fit({ ...box, right: box.right + (e.key === "ArrowLeft" ? 20 : e.key === "ArrowRight" ? -20 : 0),
            top: box.top + (e.key === "ArrowUp" ? -20 : e.key === "ArrowDown" ? 20 : 0) }, ratio.current));
        }} />
      <button className="player-close" aria-label="关闭播放器" onClick={onClose}>×</button>
      <span className="player-resize" title="拖动调整播放器大小" {...resize} />
    </>}
  </section>;
}
