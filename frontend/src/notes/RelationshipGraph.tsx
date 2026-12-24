import { useId, useLayoutEffect, useRef, useState } from "react";
import "./relationship-trace.css";
import { VisualEvidence, hasEvidence, type Evidence } from "./VisualEvidence";

export type GraphEdge = { source: string; target: string; label: string; evidence: Evidence; evidence_source?: "note" };

// Layout a small semantic graph, not a fixed set of named diagram templates.
// DFS removes only feedback edges for ranking; every original edge is rendered.
function ranksFor(nodes: string[], edges: GraphEdge[]) {
  const visited = new Set<string>();
  const active = new Set<string>();
  const forward: GraphEdge[] = [];
  function visit(node: string) {
    if (visited.has(node)) return;
    visited.add(node);
    active.add(node);
    for (const edge of edges.filter(e => e.source === node)) {
      if (active.has(edge.target)) continue;
      forward.push(edge);
      visit(edge.target);
    }
    active.delete(node);
  }
  [...nodes.filter(node => !edges.some(edge => edge.target === node)), ...nodes].forEach(visit);
  const ranks = new Map(nodes.map(node => [node, 0]));
  for (let pass = 0; pass < nodes.length; pass++) {
    for (const edge of forward) {
      ranks.set(edge.target, Math.max(ranks.get(edge.target)!, ranks.get(edge.source)! + 1));
    }
  }
  return ranks;
}

type Point = { x: number; y: number };
type Label = Point & { w: number; h: number; lines: string[] };

function measureLabel(text: string, maxWidth = 112) {
  // Conservative width estimate at the CSS 12px label size.
  const chars = Array.from(text);
  const lines: string[] = [];
  let line = "", length = 0, longest = 0;
  for (const char of chars) {
    const advance = /^[\x00-\x7f]$/.test(char) ? 8 : 13;
    if (line && length + advance > maxWidth) {
      lines.push(line);
      longest = Math.max(longest, length);
      line = "";
      length = 0;
    }
    line += char;
    length += advance;
  }
  lines.push(line);
  longest = Math.max(longest, length);
  return { lines, w: longest + 16, h: lines.length * 17 + 8 };
}

function graphLayout(nodes: string[], edges: GraphEdge[], available: number, spread = 0) {
  const rank = ranksFor(nodes, edges);
  const layers = Array.from({ length: Math.max(0, ...rank.values()) + 1 }, (_, i) => nodes.filter(node => rank.get(node) === i));
  for (let i = 1; i < layers.length; i++) {
    const previous = layers[i - 1];
    const barycentre = (name: string) => {
      const parents = edges.filter(edge => edge.target === name && previous.includes(edge.source));
      return parents.length ? parents.reduce((sum, edge) => sum + previous.indexOf(edge.source), 0) / parents.length : previous.length / 2;
    };
    layers[i].sort((a, b) => barycentre(a) - barycentre(b));
  }
  const narrow = available > 0 && available < 500;
  const dimensions = edges.map(edge => measureLabel(edge.label, narrow ? 91 : 112));
  const maxLabelHeight = Math.max(25, ...dimensions.map(label => label.h));
  const columnGap = (narrow ? 14 : 42) + spread * 28;
  const rowGap = Math.max(88, maxLabelHeight + 38) + spread * 30;
  const pad = narrow ? 12 : 20;
  const outside = edges.filter(e => rank.get(e.target)! !== rank.get(e.source)! + 1);
  // Put long edges on the side nearest their source. Each track gets room
  // for its own label, so a bypass cannot hide another connector.
  const sideOf = (e: GraphEdge) => {
    const layer = layers[rank.get(e.source)!];
    const index = layer.indexOf(e.source);
    return index < (layer.length - 1) / 2 || (index === (layer.length - 1) / 2 && outside.indexOf(e) % 2 === 0) ? "left" : "right";
  };
  const left = outside.filter(e => sideOf(e) === "left");
  const right = outside.filter(e => sideOf(e) === "right");
  const trackWidth = (edge: GraphEdge) => dimensions[edges.indexOf(edge)].w + 18;
  const sideWidth = (group: GraphEdge[]) => group.reduce((sum, e) => sum + trackWidth(e), 0);
  const leftPad = pad + sideWidth(left);
  const rightPad = pad + sideWidth(right);
  const columns = Math.max(...layers.map(layer => layer.length));
  const nodeWidth = available ? Math.max(narrow ? 86 : 104, Math.min(132, Math.floor((available - leftPad - rightPad - (columns - 1) * columnGap) / columns))) : 132;
  const nodeHeight = Math.max(54, 22 + Math.ceil(Math.max(...nodes.map(name => Array.from(name).length)) / Math.floor((nodeWidth - 20) / 15)) * 18);
  const bodyWidth = columns * (nodeWidth + columnGap) - columnGap;
  const width = bodyWidth + leftPad + rightPad;
  const trackPadding = outside.length ? 14 + Math.floor(outside.length / 2) * 5 : 0;
  const height = layers.length * (nodeHeight + rowGap) - rowGap + 2 * (pad + trackPadding);
  const positions = new Map(layers.flatMap((layer, row) => layer.map((name, col) => [name, {
    x: leftPad + (bodyWidth - (layer.length * (nodeWidth + columnGap) - columnGap)) / 2 + col * (nodeWidth + columnGap),
    y: pad + trackPadding + row * (nodeHeight + rowGap),
  }] as const)));
  const port = (edge: GraphEdge, incoming: boolean, top: boolean) => {
    const name = incoming ? edge.target : edge.source;
    const other = (e: GraphEdge, inc: boolean) => inc ? e.source : e.target;
    const upper = (e: GraphEdge, inc: boolean) => inc ? rank.get(e.source)! < rank.get(e.target)! : rank.get(e.target)! <= rank.get(e.source)!;
    const group = edges.flatMap(e => [
      ...(e.source === name && upper(e, false) === top ? [{ e, inc: false }] : []),
      ...(e.target === name && upper(e, true) === top ? [{ e, inc: true }] : []),
    ]).sort((a,b) => {
      const position = ({e, inc}: {e:GraphEdge; inc:boolean}) => outside.includes(e)
        ? (sideOf(e) === "left" ? -1000 : width + 1000) : positions.get(other(e,inc))!.x;
      return position(a) - position(b);
    });
    const index = group.findIndex(item => item.e === edge && item.inc === incoming);
    return positions.get(name)!.x + nodeWidth * (index + 1) / (group.length + 1);
  };
  const routes = edges.map(edge => {
    const source = positions.get(edge.source)!;
    const target = positions.get(edge.target)!;
    if (!outside.includes(edge)) {
      const from = port(edge, false, false), to = port(edge, true, true);
      const start = source.y + nodeHeight, end = target.y - 4;
      const mid = (start + end) / 2;
      const point = (t: number) => ({
        x: from + (to - from) * (3 * t * t - 2 * t * t * t),
        y: (1 - t) ** 3 * start + 3 * (1 - t) ** 2 * t * mid + 3 * (1 - t) * t * t * mid + t ** 3 * end,
      });
      const points = [.5, .28, .72, .14, .86, .38, .62].map(point);
      return { d: `M ${from} ${start} C ${from} ${mid}, ${to} ${mid}, ${to} ${end}`, points };
    }
    const isLeft = sideOf(edge) === "left";
    const group = isLeft ? left : right;
    const index = group.indexOf(edge);
    const offset = pad + group.slice(0,index).reduce((sum,e) => sum + trackWidth(e), 0) + trackWidth(edge) / 2;
    const x = isLeft ? offset : width - offset;
    const forward = target.y > source.y;
    const startX = port(edge, false, !forward), endX = port(edge, true, forward);
    const start = source.y + (forward ? nodeHeight : 0), end = target.y + (forward ? -4 : nodeHeight + 4);
    const departure = start + (forward ? 1 : -1) * (15 + index * 5);
    const arrival = end + (forward ? -1 : 1) * (15 + index * 5);
    return { d: `M ${startX} ${start} V ${departure} H ${x} V ${arrival} H ${endX} V ${end}`, points: [
      ...[.5,.34,.66,.22,.78].map(t => ({x,y: departure + t * (arrival - departure)})),
      { x: (startX + x) / 2, y: departure }, { x: (endX + x) / 2, y: arrival },
    ] };
  });
  const reserved: { x: number; y: number; w: number; h: number }[] = [...positions.values()].map(({ x, y }) => ({ x, y, w: nodeWidth, h: nodeHeight }));
  const labels: Label[] = [];
  let allExplicit = true;
  for (const [i, route] of routes.entries()) {
    const { w,h,lines } = dimensions[i];
    const fits = (p: Point) => p.x - w / 2 >= 0 && p.x + w / 2 <= width && p.y - h / 2 >= 0 && p.y + h / 2 <= height &&
      reserved.every(r => p.x + w / 2 + 3 < r.x || p.x - w / 2 - 3 > r.x + r.w || p.y + h / 2 + 3 < r.y || p.y - h / 2 - 3 > r.y + r.h);
    const point = route.points.find(fits);
    if (!point) allExplicit = false;
    const chosen = point ?? route.points[0];
    reserved.push({ x: chosen.x - w / 2, y: chosen.y - h / 2, w,h });
    labels.push({ ...chosen, w,h,lines });
  }
  return { width, height, positions, routes, labels, nodeWidth, nodeHeight, allExplicit };
}

function readableLayout(nodes: string[], edges: GraphEdge[], available: number) {
  let layout = graphLayout(nodes, edges, available);
  for (let attempt = 1; !layout.allExplicit && attempt <= 4; attempt++) {
    layout = graphLayout(nodes, edges, available, attempt);
  }
  return layout;
}

// Do not infer causation from taxonomy, examples, generic arrows or order.
function isCausalEdge(edge: GraphEdge) {
  return /^(?:(?:直接|间接|进一步|可能|会|可|从而|进而|因此|因而)*(?:导致|引起|造成|诱发|促进|促使|抑制|阻碍|影响|驱动|触发|加剧|缓解|决定)|(?:causes?|leads to|results in|triggers?|drives?|inhibits?|promotes?|affects?))$/i.test(edge.label.trim().replace(/[：:。]$/, ""))
    && hasEvidence(edge.evidence);
}

// A causal hop counts connections, not elapsed time. Traverse each edge
// once, preserving branching, convergence and feedback without looping.
function influenceTrace(edges: GraphEdge[], start: string) {
  const distance = new Map([[start, 0]]);
  const queue = [start];
  for (let cursor = 0; cursor < queue.length; cursor++) {
    const source = queue[cursor];
    for (const edge of edges) {
      if (edge.source !== source || !isCausalEdge(edge) || distance.has(edge.target)) continue;
      distance.set(edge.target, distance.get(source)! + 1);
      queue.push(edge.target);
    }
  }
  const hops = new Map<number, number>();
  edges.forEach((edge, index) => {
    if (isCausalEdge(edge) && distance.has(edge.source)) hops.set(index, distance.get(edge.source)! + 1);
  });
  return { distance, hops, maxHop: Math.max(0, ...hops.values()) };
}

export function RelationshipGraph({ nodes, edges, evidence, evidenceSource, interpretation = false }: { nodes: string[]; edges: GraphEdge[]; evidence?: Evidence; evidenceSource?: "note"; interpretation?: boolean }) {
  const marker = useId() + "-graph-arrow";
  const activeMarker = marker + "-active";
  const candidates = interpretation ? [] : nodes.filter(name => edges.some(edge => edge.source === name && isCausalEdge(edge)));
  const defaultOrigin = candidates.find(name => !edges.some(edge => edge.target === name && isCausalEdge(edge))) ?? candidates[0] ?? "";
  const [selectedOrigin, setSelectedOrigin] = useState(defaultOrigin);
  const origin = candidates.includes(selectedOrigin) ? selectedOrigin : defaultOrigin;
  const [active, setActive] = useState(false);
  const [hop, setHop] = useState(0);
  const trace = influenceTrace(edges, origin);
  const tracing = active && !!origin;
  const current = Math.min(hop, trace.maxHop);
  const currentRelations = edges.filter((_, index) => trace.hops.get(index) === current);
  const newTargets = nodes.filter(name => trace.distance.get(name) === current);
  const edgeState = (index: number) => {
    const level = trace.hops.get(index);
    return !tracing || level === undefined || level > current ? undefined : level === current ? "current" : "reached";
  };
  const nodeState = (name: string) => {
    const level = trace.distance.get(name);
    return !tracing || level === undefined || level > current ? undefined :
      level === 0 ? "origin" : level === current ? "current" : "reached";
  };
  const drawing = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(0);
  useLayoutEffect(() => {
    const element = drawing.current!;
    const update = () => setAvailable(element.clientWidth);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const { width, height, positions, routes, labels, nodeWidth, nodeHeight, allExplicit } = readableLayout(nodes, edges, available);
  const overflow = available > 0 && width > available;
  const hasNoteEvidence = evidenceSource === "note" || (interpretation && edges.some(edge => edge.evidence_source === "note"));
  const relations = <ol className="inline-visual-graph-relations" role="list" aria-label={interpretation ? "解读关系说明" : "关系说明"}>
    {edges.map((edge, index) => <li key={index}>
      <div className="inline-visual-graph-relation"><div><strong>{edge.source}</strong><span className="inline-visual-graph-label"> {edge.label} → </span><strong>{edge.target}</strong></div>
        <details><summary>{hasNoteEvidence ? ((interpretation ? edge.evidence_source : evidenceSource) === "note" ? "笔记原句" : "材料原句") : interpretation ? "原文依据" : "原句依据"}</summary><div>{!hasNoteEvidence && <strong>材料原句</strong>}<VisualEvidence evidence={edge.evidence} /></div></details>
      </div>
    </li>)}
  </ol>;
  return (
    <div className="inline-visual-graph">
      {interpretation && <div className="inline-visual-interpretation-notice">关系概括，非材料原话。</div>}
      {!!candidates.length && <div className="graph-trace-controls">
        <button type="button" className="graph-trace-toggle" aria-expanded={tracing} onClick={() => { setActive(!tracing); setHop(0); }}>
          {tracing ? "返回完整关系图" : "跟随影响"}
        </button>
        {tracing && <>
          <label>起点 <select aria-label="选择影响起点" value={origin} onChange={event => { setSelectedOrigin(event.target.value); setHop(0); }}>
            {candidates.map(name => <option key={name} value={name}>{name}</option>)}
          </select></label>
          <div className="graph-trace-nav" role="group" aria-label="影响路径导航">
            <button type="button" disabled={current === 0} onClick={() => setHop(current - 1)}>上一层</button>
            <span>{current} / {trace.maxHop}</span>
            <button type="button" disabled={current === trace.maxHop} onClick={() => setHop(current + 1)}>下一层</button>
          </div>

        </>}
      </div>}
      {overflow && <div className="inline-visual-graph-hint">横向滚动查看完整关系图 ↔</div>}
      <div ref={drawing} className="inline-visual-graph-drawing" tabIndex={overflow ? 0 : undefined} role="region" aria-label={overflow ? "关系图，可横向滚动" : "关系图"}>
        <svg viewBox={`0 0 ${width} ${height}`} width={width} height={height} aria-hidden="true" focusable="false">
          <defs>{[marker, activeMarker].map((id, index) => <marker key={id} id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path className={"inline-visual-arrowhead" + (index ? " is-active" : "")} d="M 0 0 L 10 5 L 0 10 Z" /></marker>)}</defs>
          {routes.map(({ d }, i) => <path key={i} className="inline-visual-edge" data-graph-edge={i} data-trace-state={edgeState(i)} d={d} markerEnd={`url(#${edgeState(i) === "current" ? activeMarker : marker})`} />)}
          {nodes.map(name => {
            const { x, y } = positions.get(name)!;
            return <g key={name} data-graph-node={name} data-trace-state={nodeState(name)} className="inline-visual-node inline-visual-graph-node"><rect x={x} y={y} width={nodeWidth} height={nodeHeight} rx={8} /><foreignObject x={x + 8} y={y + 5} width={nodeWidth - 16} height={nodeHeight - 10}><div className="inline-visual-node-label">{name}</div></foreignObject></g>;
          })}
          {labels.map(({ x, y, w, h, lines }, i) => <g key={i} className="inline-visual-graph-key" data-graph-label={i} aria-hidden="true" transform={`translate(${x},${y})`}><rect x={-w / 2} y={-h / 2} width={w} height={h} rx={6}/><text textAnchor="middle" dominantBaseline="central">{lines.map((line,j) => <tspan key={j} x={0} y={(j - (lines.length - 1)/2) * 17}>{line}</tspan>)}</text></g>)}
        </svg>
      </div>
      {tracing && <div className="graph-trace-summary" aria-live="polite">
            <strong>{current === 0 ? "起因" : current === 1 ? "直接影响（按图中连接）" : "间接影响路径"}</strong>
            <span>{current === 0 ? origin : newTargets.length ? "新涉及：" + newTargets.join("、") : "本层无新节点，关系指向已涉及节点"}</span>
            {current > 0 && <ul>{currentRelations.map((edge, index) => <li key={index}>{edge.source} · {edge.label} → {edge.target}</li>)}</ul>}
            <small>按因果连接层数展开，并非真实时间或变化量；其他关系保留在图中。</small>
          </div>}
      {allExplicit ? <details className="inline-visual-graph-disclosure inline-visual-evidence">
        <summary>{hasNoteEvidence ? "查看图表依据" : "查看原文依据"}</summary>
        {relations}
        {evidence && <div className="inline-visual-graph-source"><strong>{evidenceSource === "note" ? "图所依据的笔记原句" : "图所依据的材料原句"}</strong><VisualEvidence evidence={evidence} /></div>}
      </details> : <>
        {relations}
        {evidence && <details className="inline-visual-evidence"><summary>{evidenceSource === "note" ? "查看笔记原句" : "查看材料原句"}</summary><VisualEvidence evidence={evidence} /></details>}
      </>}
    </div>
  );
}
