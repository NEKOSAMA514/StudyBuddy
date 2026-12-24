import { useId, useLayoutEffect, useRef, useState } from "react";
import "./relationship-trace.css";

export type GraphEdge = { source: string; target: string; label: string; evidence: string };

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

function graphLayout(nodes: string[], edges: GraphEdge[], available: number) {
  const rank = ranksFor(nodes, edges);
  const layers = Array.from({ length: Math.max(0, ...rank.values()) + 1 }, (_, i) => nodes.filter(node => rank.get(node) === i));
  // Keep children aligned with their parents regardless of the model's node
  // list order. Multi-parent nodes sit near the mean of incoming neighbours.
  for (let i = 1; i < layers.length; i++) {
    const previous = layers[i - 1];
    const barycentre = (name: string) => {
      const parents = edges.filter(edge => edge.target === name && previous.includes(edge.source));
      return parents.length ? parents.reduce((sum, edge) => sum + previous.indexOf(edge.source), 0) / parents.length : previous.length / 2;
    };
    layers[i].sort((a, b) => barycentre(a) - barycentre(b));
  }
  const narrow = available > 0 && available < 500;
  const columnGap = narrow ? 14 : 30;
  const rowGap = 86;
  const pad = narrow ? 12 : 20;
  // An outside track avoids drawing long/feedback edges through intermediate nodes.
  const outside = edges.filter(e => rank.get(e.target)! !== rank.get(e.source)! + 1);
  const side = (count: number) => count ? 14 + count * 24 : 0;
  const leftPad = pad + side(Math.ceil(outside.length / 2));
  const rightPad = pad + side(Math.floor(outside.length / 2));
  const columns = Math.max(...layers.map(layer => layer.length));
  const nodeWidth = available ? Math.max(96, Math.min(132, Math.floor((available - leftPad - rightPad - (columns - 1) * columnGap) / columns))) : 132;
  const nodeHeight = Math.max(54, 22 + Math.ceil(Math.max(...nodes.map(name => Array.from(name).length)) / Math.floor((nodeWidth - 20) / 15)) * 18);
  const bodyWidth = columns * (nodeWidth + columnGap) - columnGap;
  const width = bodyWidth + leftPad + rightPad;
  const trackPadding = outside.length ? 20 + Math.floor(outside.length / 2) * 6 : 0;
  const height = layers.length * (nodeHeight + rowGap) - rowGap + 2 * (pad + trackPadding);
  const positions = new Map(layers.flatMap((layer, row) => layer.map((name, col) => [name, {
    x: leftPad + (bodyWidth - (layer.length * (nodeWidth + columnGap) - columnGap)) / 2 + col * (nodeWidth + columnGap),
    y: pad + trackPadding + row * (nodeHeight + rowGap),
  }] as const)));
  const port = (edge: GraphEdge, incoming: boolean) => {
    const key = incoming ? "target" : "source";
    const other = incoming ? "source" : "target";
    const group = edges.filter(e => e[key] === edge[key] && !outside.includes(e))
      .sort((a, b) => positions.get(a[other])!.x - positions.get(b[other])!.x);
    return positions.get(edge[key])!.x + nodeWidth * (group.indexOf(edge) + 1) / (group.length + 1);
  };
  const shared = new Map<GraphEdge, { x: number; y: number; text: string; w: number }>();
  for (const node of nodes) {
    const outgoing = edges.filter(e => e.source === node && !outside.includes(e));
    if (outgoing.length < 3 || outgoing.some(e => e.label !== outgoing[0].label)) continue;
    const text = outgoing[0].label;
    const w = 24 + Array.from(text).reduce((length, char) => length + (/^[\x00-\x7f]$/.test(char) ? 8 : 13), 0);
    if (w > 134) continue;
    const source = positions.get(node)!;
    const label = { x: source.x + nodeWidth / 2, y: source.y + nodeHeight + 23, text, w };
    outgoing.forEach(edge => shared.set(edge, label));
  }
  const routes = edges.map(edge => {
    const source = positions.get(edge.source)!;
    const target = positions.get(edge.target)!;
    const track = outside.indexOf(edge);
    if (track < 0) {
      const from = port(edge, false), to = port(edge, true);
      const start = source.y + nodeHeight, end = target.y - 4;
      const group = shared.get(edge);
      if (group) {
        const forkY = start + 42;
        return { d: `M ${group.x} ${start} V ${forkY} H ${to} V ${end}`, points: [{ x: to, y: (forkY + end) / 2 }], labelPoints: [] };
      }
      const mid = (start + end) / 2;
      // Several candidate positions let labels sit on their own connector even
      // when branches converge or two curves cross at the centre of a row.
      const point = (t: number) => ({
        x: from + (to - from) * (3 * t * t - 2 * t * t * t),
        y: (1 - t) ** 3 * start + 3 * (1 - t) * t * mid + t ** 3 * end,
      });
      const points = [.5, .28, .72, .14, .86].map(point);
      return { d: `M ${from} ${start} C ${from} ${mid}, ${to} ${mid}, ${to} ${end}`, points, labelPoints: points };
    }
    const left = track % 2 === 0;
    const offset = 12 + Math.floor(track / 2) * 24;
    const x = left ? offset : width - offset;
    const forward = target.y > source.y;
    // Exit beneath source, enter above destination, bypass all intervening rows.
    const startX = source.x + nodeWidth / 2, endX = target.x + nodeWidth / 2;
    const start = source.y + (forward ? nodeHeight : 0), end = target.y + (forward ? -4 : nodeHeight + 4);
    const departure = start + (forward ? 1 : -1) * (18 + Math.floor(track / 2) * 6);
    const arrival = end + (forward ? -1 : 1) * (18 + Math.floor(track / 2) * 6);
    const horizontal = [{ x: (startX + x) / 2, y: departure }, { x: (endX + x) / 2, y: arrival }].filter(p => Math.abs(p.x - x) > 40);
    return { d: `M ${startX} ${start} V ${departure} H ${x} V ${arrival} H ${endX} V ${end}`, labelPoints: horizontal, points: [
      { x, y: (departure + arrival) / 2 },
      { x, y: departure + (arrival - departure) / 3 },
      { x, y: departure + (arrival - departure) * 2 / 3 },
    ] };
  });
  const reserved: { x: number; y: number; w: number; h: number }[] = [...positions.values()].map(({ x, y }) => ({ x, y, w: nodeWidth, h: nodeHeight }));
  const sharedLabels = [...new Set(shared.values())];
  sharedLabels.forEach(({ x, y, w }) => reserved.push({ x: x - w / 2, y: y - 11, w, h: 22 }));
  const labels = routes.map((route, i) => {
    const label = edges[i].label;
    const labelWidth = 26 + Array.from(label).reduce((length, char) => length + (/^[\x00-\x7f]$/.test(char) ? 8 : 13), 0);
    const fits = (p: { x: number; y: number }, w: number) => p.x - w / 2 >= 0 && p.x + w / 2 <= width && p.y >= 12 && p.y <= height - 12 &&
      reserved.every(r => p.x + w / 2 + 2 < r.x || p.x - w / 2 - 2 > r.x + r.w || p.y + 13 < r.y || p.y - 13 > r.y + r.h);
    const withLabel = labelWidth <= 134 ? route.labelPoints.find(p => fits(p, labelWidth)) : undefined;
    const point = withLabel ?? route.points.find(p => fits(p, 22)) ?? route.points[0];
    const w = withLabel ? labelWidth : 22;
    reserved.push({ x: point.x - w / 2, y: point.y - 11, w, h: 22 });
    return { ...point, w, text: withLabel ? `${i + 1} · ${label}` : String(i + 1), explicit: !!withLabel || shared.has(edges[i]) };
  });
  return { width, height, positions, routes, labels: [...labels, ...sharedLabels], nodeWidth, nodeHeight, allExplicit: labels.every(label => label.explicit) };
}

// Do not infer causation from taxonomy, examples, generic arrows or order.
function isCausalEdge(edge: GraphEdge) {
  return /^(?:(?:直接|间接|进一步|可能|会|可|从而|进而|因此|因而)*(?:导致|引起|造成|诱发|促进|促使|抑制|阻碍|影响|驱动|触发|加剧|缓解|决定)|(?:causes?|leads to|results in|triggers?|drives?|inhibits?|promotes?|affects?))$/i.test(edge.label.trim().replace(/[：:。]$/, ""))
    && !!edge.evidence.trim();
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

export function RelationshipGraph({ nodes, edges, evidence, interpretation = false }: { nodes: string[]; edges: GraphEdge[]; evidence?: string; interpretation?: boolean }) {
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
  const { width, height, positions, routes, labels, nodeWidth, nodeHeight, allExplicit } = graphLayout(nodes, edges, available);
  const overflow = available > 0 && width > available;
  const relations = <ol className="inline-visual-graph-relations" role="list" aria-label={interpretation ? "解读关系说明" : "关系说明"}>
    {edges.map((edge, index) => <li key={index}>
      <span className="inline-visual-graph-number" aria-hidden="true">{index + 1}</span>
      <div className="inline-visual-graph-relation"><div><strong>{edge.source}</strong><span className="inline-visual-graph-label"> {edge.label} → </span><strong>{edge.target}</strong></div>
        <details><summary>{interpretation ? "查看该关系的材料原句" : "原句依据"}</summary><div>{edge.evidence}</div></details>
      </div>
    </li>)}
  </ol>;
  return (
    <div className="inline-visual-graph">
      {interpretation && <div className="inline-visual-interpretation-notice">基于材料的关系解读，节点与关系为概括，并非材料原话。每条关系下方可查看相应原句。</div>}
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
          {labels.map(({ x, y, w, text }, i) => <g key={i} className="inline-visual-graph-key" transform={`translate(${x},${y})`}><rect x={-w / 2} y={-11} width={w} height={22} rx={11}/><text textAnchor="middle" dominantBaseline="central">{text}</text></g>)}
        </svg>
      </div>
      {tracing && <div className="graph-trace-summary" aria-live="polite">
            <strong>{current === 0 ? "起因" : current === 1 ? "直接影响（按图中连接）" : "间接影响路径"}</strong>
            <span>{current === 0 ? origin : newTargets.length ? "新涉及：" + newTargets.join("、") : "本层无新节点，关系指向已涉及节点"}</span>
            {current > 0 && <ul>{currentRelations.map((edge, index) => <li key={index}>{edge.source} · {edge.label} → {edge.target}</li>)}</ul>}
            <small>按因果连接层数展开，并非真实时间或变化量；其他关系保留在图中。</small>
          </div>}
      {interpretation ? relations : allExplicit ? <details className="inline-visual-graph-disclosure inline-visual-evidence">
        <summary>查看关系说明与原句依据</summary>
        {relations}
        {evidence && <div className="inline-visual-graph-source"><strong>图所依据的材料原句</strong><div>{evidence}</div></div>}
      </details> : <>
        {relations}
        {evidence && <details className="inline-visual-evidence"><summary>查看材料原句</summary><div>{evidence}</div></details>}
      </>}
    </div>
  );
}
