import { useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { bounds, expandablePaths, layoutMap, mapFont, type MapLayout, type MindMap } from "./mindMapLayout";

const colors = [
  ["#176f6b", "#a4e6d6", "#dcf3ed", "#163d39"],
  ["#3c69a7", "#b2d2fa", "#e3efff", "#213c5c"],
  ["#98561b", "#f4cc97", "#fff0d9", "#49331f"],
  ["#77499e", "#dfbdf7", "#f2e8fc", "#402d51"],
  ["#a13b5a", "#f5bace", "#fbe8f0", "#4f2535"],
  ["#4a6b26", "#c0e5a0", "#eaf4df", "#2e4120"],
];

type MapProps = { tree: MindMap; opened: Set<string> };

// 导出时只绘制浅色图形和文字，不附带画布控件或视口变换。
function Drawing({ layout, opened, toggle }: { layout: MapLayout; opened: Set<string>; toggle?: (id: string) => void }) {
  const color = (light: string, dark: string) => toggle ? `light-dark(${light}, ${dark})` : light;
  const accent = (i: number) => color(colors[i % colors.length][0], colors[i % colors.length][1]);
  return <g fontFamily={mapFont} style={{ fontKerning: "none", fontVariantLigatures: "none" }}>
    {layout.links.map(({ path, branch, primary }, i) => <path key={i} d={path} fill="none"
      stroke={accent(branch)} strokeWidth={primary ? 2.6 : 1.65} opacity=".68" strokeLinecap="round" />)}
    {layout.dividers.map(({ x, y, halfWidth, branch }, i) =>
      <g key={i} className="mind-map-divider" aria-hidden="true" pointerEvents="none"
        transform={`translate(${x} ${y})`} color={accent(branch)}>
        <path d={`M${-halfWidth} 0H-6 M6 0H${halfWidth}`} stroke="currentColor" strokeLinecap="round" opacity=".3" />
        <path d="M0 -2.5 2.5 0 0 2.5 -2.5 0Z" fill="currentColor" opacity=".55" />
      </g>)}
    {layout.nodes.map(({ id, title, depth, expandable, branch, direction, x, y, width, height, weight, runs }) => {
      const root = depth === 0;
      const button = expandable && toggle;
      const ink = root ? color("#ffffff", "#163244") : depth === 1 ? accent(branch) : color("#243c4a", "#e0edf3");
      const palette = colors[branch % colors.length];
      const fill = root ? color("#224e69", "#acd7ee") : depth === 1 ? color(palette[2], palette[3]) : color("#fff", "#20252a");
      return <g key={id} transform={`translate(${x} ${y})`}
        {...(button && {
          role: "button", tabIndex: 0, "aria-label": title, "aria-expanded": opened.has(id),
          onClick: () => toggle(id),
          onKeyDown: (event: React.KeyboardEvent) => {
            if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(id); }
          },
        })}>
        {(root || expandable) && <rect x={-width / 2} y={-height / 2} width={width} height={height}
          rx={root ? 15 : depth === 1 ? 11 : 8} fill={fill} stroke={depth > 1 ? accent(branch) : "none"} strokeOpacity=".48" />}
        <text fontWeight={weight} fill={ink}>{runs.map((r, j) =>
          <tspan key={j} x={r.x} y={r.y} fontSize={r.size}>{r.text}</tspan>)}</text>
        {button && <g transform={`translate(${direction * width / 2} 0)`} aria-hidden="true">
          <circle r="10" fill={color("#fff", "#20252a")} stroke={accent(branch)} strokeWidth="1.4" />
          <path d={opened.has(id) ? "M-4 0H4" : "M-4 0H4M0 -4V4"} stroke={accent(branch)} strokeWidth="1.6" />
        </g>}
      </g>;
    })}
  </g>;
}

type Point = { x: number; y: number };
type Camera = Point & { scale: number };
const minReadingScale = .85;

function gesture(points: Map<number, Point>) {
  const [a, b] = points.values();
  return b ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, span: Math.hypot(a.x - b.x, a.y - b.y) }
    : { ...a, span: 0 };
}

function centerWithin(center: number, start: number, length: number, viewport: number) {
  if (length <= viewport) return start + length / 2;
  return Math.max(start + viewport / 2, Math.min(center, start + length - viewport / 2));
}

export function MindMapCanvas({ tree, opened, setOpened, fullscreen, onExport }: MapProps & {
  setOpened: (next: Set<string>) => void; fullscreen: boolean; onExport: () => void;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ width: 1, height: 1 });
  const [camera, setCamera] = useState<Camera | null>(null);
  const pointers = useRef(new Map<number, Point>());
  const narrow = size.width < 560;
  const paths = useMemo(() => expandablePaths(tree.branches), [tree]);
  const layout = useMemo(() => layoutMap(tree, opened, narrow), [tree, opened, narrow]);
  const fit = Math.min(size.width / layout.width, size.height / layout.height, 1.5);
  const view = camera ?? { x: layout.left + layout.width / 2, y: layout.top + layout.height / 2, scale: fit };
  const w = size.width / view.scale, h = size.height / view.scale;

  // 指针相对画布中心的偏移换算成导图坐标，缩放时保持指针下的内容不动。
  function move(factor: number, from: Point = { x: 0, y: 0 }, to = from) {
    setCamera(current => {
      const { x, y, scale } = current ?? view;
      const next = Math.min(4, Math.max(Math.min(fit, .25), scale * factor));
      return { scale: next, x: x + from.x / scale - to.x / next, y: y + from.y / scale - to.y / next };
    });
  }
  function point(event: { clientX: number; clientY: number }) {
    const rect = svg.current!.getBoundingClientRect();
    return { x: event.clientX - rect.left - rect.width / 2, y: event.clientY - rect.top - rect.height / 2 };
  }
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([{ contentRect }]) => {
      if (contentRect.width && contentRect.height) {
        setSize({ width: contentRect.width, height: contentRect.height });
        setCamera(null);
      }
    });
    observer.observe(svg.current!);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const element = svg.current!;
    function wheel(event: WheelEvent) {
      if (!fullscreen && !element.matches(":focus-within")) return;
      event.preventDefault();
      move(Math.exp(-Math.max(-180, Math.min(180, event.deltaY)) * .002), point(event));
    }
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  });
  function down(event: PointerEvent<SVGSVGElement>) {
    if (event.button !== 0 || (event.target as Element).closest('[role="button"]')) return;
    event.currentTarget.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture(event.pointerId);
    pointers.current.set(event.pointerId, point(event));
  }
  function drag(event: PointerEvent<SVGSVGElement>) {
    const points = pointers.current;
    if (!points.has(event.pointerId)) return;
    const before = gesture(points);
    points.set(event.pointerId, point(event));
    const after = gesture(points);
    move(before.span && after.span ? after.span / before.span : 1, before, after);
  }
  // 图变大时聚焦刚打开的节点和它的子项，避免每点一次都把整张图缩小。
  const focusPath = useRef<string | null>(null);
  useLayoutEffect(() => {
    const id = focusPath.current;
    focusPath.current = null;
    if (!id || fit >= minReadingScale) {
      setCamera(null);
      return;
    }
    const selected = layout.nodes.filter(n => n.id === id || n.id.startsWith(id + "."));
    const context = bounds([...selected, ...layout.nodes.filter(n => id.startsWith(n.id + "."))]);
    const local = context.width * minReadingScale <= size.width && context.height * minReadingScale <= size.height
      ? context : bounds(selected);
    const scale = Math.max(minReadingScale, Math.min(1.2, size.width / local.width, size.height / local.height));
    const y = local.top + (narrow ? Math.min(local.height, size.height / scale) : local.height) / 2;
    setCamera({
      x: centerWithin(local.left + local.width / 2, layout.left, layout.width, size.width / scale),
      y: centerWithin(y, layout.top, layout.height, size.height / scale), scale,
    });
  }, [layout, fit, size, narrow]);

  function toggle(id: string) {
    focusPath.current = id;
    const next = new Set(opened);
    if (next.has(id)) {
      for (const path of next) if (path === id || path.startsWith(id + ".")) next.delete(path);
    } else next.add(id);
    setOpened(next);
  }
  return <div className="mind-map-canvas">
    <div className="mind-map-viewport">
      <svg ref={svg} tabIndex={0} role="group" aria-label={tree.topic + "思维导图画布"}
        viewBox={`${view.x - w / 2} ${view.y - h / 2} ${w} ${h}`}
        onPointerDown={down} onPointerMove={drag} onLostPointerCapture={e => pointers.current.delete(e.pointerId)}
        onKeyDown={e => {
          if (e.key === "Escape" && !fullscreen) (e.target as SVGElement).blur();
        }}>
        <Drawing layout={layout} opened={opened} toggle={toggle} />
      </svg>
    </div>
    <div className="mind-map-tools">
      <div>
        <button type="button" aria-label="缩小" onClick={() => move(1 / 1.2)}>−</button>
        <button type="button" aria-label="恢复原始大小" onClick={() => move(1 / view.scale)}>{Math.round(view.scale * 100)}%</button>
        <button type="button" aria-label="放大" onClick={() => move(1.2)}>+</button>
        <button type="button" onClick={() => setCamera(null)}>适应窗口</button>
      </div>
      <div>
        <button type="button" disabled={opened.size === paths.length} onClick={() => setOpened(new Set(paths))}>全部展开</button>
        <button type="button" disabled={!opened.size} onClick={() => setOpened(new Set())}>全部收起</button>
        <button type="button" className="map-export-action" onClick={onExport}>导出图片</button>
      </div>
    </div>
  </div>;
}

async function png(svg: SVGSVGElement) {
  const source = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(svg)], { type: "image/svg+xml" }));
  try {
    const image = new Image();
    image.src = source;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth;
    canvas.height = image.naturalHeight;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0);
    return await new Promise<Blob>((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject()));
  } finally {
    URL.revokeObjectURL(source);
  }
}

export function MindMapExport({ tree, opened, title }: MapProps & { title: string }) {
  const [all, setAll] = useState(true);
  const [preview, setPreview] = useState<{ all: boolean; url: string } | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const layout = useMemo(() => layoutMap(tree, all ? null : opened, false), [tree, all, opened]);
  const { width, height, left, top } = layout;
  // 限制单边和像素总量，长文导图也按比例输出整图。
  const ratio = Math.min(3, 8192 / Math.max(width, height), Math.sqrt(16_777_216 / (width * height)));
  useEffect(() => {
    let disposed = false;
    let url = "";
    png(svg.current!).then(blob => {
      if (disposed) return;
      url = URL.createObjectURL(blob);
      setPreview({ all, url });
    }).catch(() => { if (!disposed) setPreview({ all, url: "" }); });
    return () => { disposed = true; if (url) URL.revokeObjectURL(url); };
  }, [layout, all]);
  return <>
    <div className="mind-map-options">
      <label><input type="radio" name="map-range" checked={all} onChange={() => setAll(true)} />完整导图</label>
      <label><input type="radio" name="map-range" checked={!all} onChange={() => setAll(false)} />当前展开状态</label>
    </div>
    <div hidden>
      <svg ref={svg} width={Math.ceil(width * ratio)} height={Math.ceil(height * ratio)} viewBox={`${left} ${top} ${width} ${height}`}>
        <Drawing layout={layout} opened={opened} />
      </svg>
    </div>
    {preview?.all !== all ? <p role="status">正在生成预览…</p> : preview.url ? <>
      <img className="mind-map-png" src={preview.url} alt="思维导图导出预览" />
      <div className="settings-actions">
        <a className="primary" href={preview.url} download={title + " 思维导图.png"}>下载 PNG</a>
      </div>
    </> : <p role="alert">无法生成图片，请关闭后重试。</p>}
  </>;
}
