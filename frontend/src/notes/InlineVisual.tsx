import { useId, useLayoutEffect, useRef, useState } from "react";
import { VisualEvidence, type Evidence } from "./VisualEvidence";
import { useVisualPlayback } from "./useVisualPlayback";
import type { KeyboardEvent } from "react";
import { RelationshipGraph, type GraphEdge } from "./RelationshipGraph";
import "../styles/inline-visual.css";
import { ScenePlayer, type SceneSpec } from "./ScenePlayer";
import { SceneMathText } from "./SceneMathText";
import { Trajectory, type TrajectorySpec } from "./Trajectory";
import { MatrixVisual, type MatrixSpec } from "./MatrixVisual";
import { RelativePosition, type PositionSpec } from "./RelativePosition";

type VisualOperation = { source: number; ref: number; mode: "point" | "copy"; label: string };

export type InlineVisualSpec =
  | SceneSpec
  | TrajectorySpec
  | MatrixSpec
  | PositionSpec
  | {
      kind: "drawing";
      anchor: string;
      question: string;
      evidence: string;
      evidence_source: "note";
      svg: string;
    }
  | {
      kind: "compare";
      anchor: string;
      question: string;
      evidence?: Evidence;
      evidence_source?: "note";
      cases: { label: string; subject: string; target: string; relation: string }[];
    }
  | {
      kind: "steps";
      anchor: string;
      question: string;
      evidence?: Evidence;
      evidence_source?: "note";
      nodes: string[];
      initial: (number | null)[];
      tracks: { label: string; operations: VisualOperation[] }[];
    }
  | {
      kind: "flow";
      anchor: string;
      question: string;
      evidence?: Evidence;
      evidence_source?: "note";
      stages: string[];
    }
  | {
      kind: "bars";
      anchor: string;
      question: string;
      evidence?: Evidence;
      evidence_source?: "note";
      unit: string;
      series: { label: string; value: number }[];
    }
  | {
      kind: "interpretation";
      anchor: string;
      question: string;
      nodes: string[];
      edges: GraphEdge[];
      evidence?: never;
    }
  | {
      kind: "graph";
      anchor: string;
      question: string;
      evidence?: Evidence;
      evidence_source?: "note";
      nodes: string[];
      edges: GraphEdge[];
    };

type StepsSpec = Extract<InlineVisualSpec, { kind: "steps" }>;

function stateAt(initial: StepsSpec["initial"], operations: VisualOperation[], step: number) {
  const state = [...initial];
  for (const op of operations.slice(0, step)) {
    state[op.source] = op.mode === "copy" ? state[op.ref] : op.ref;
  }
  return state;
}

function initialStep(visual: StepsSpec, count: number) {
  for (let step = 1; step <= count; step++) {
    const states = visual.tracks.map((track) =>
      stateAt(visual.initial, track.operations, step).join(","),
    );
    if (new Set(states).size > 1) return step;
  }
  return 0;
}

function isDetached(baseline: (number | null)[], refs: (number | null)[], index: number) {
  return (baseline[index] != null || baseline.includes(index)) && refs[index] == null && !refs.includes(index);
}

function pointerDimensions(nodes: string[], labelSize?: number) {
  const longest = Math.max(1, labelSize ?? 1, ...nodes.map((name) => Array.from(name).length));
  const nodeWidth = Math.max(64, Math.min(150, longest * 13 + 20));
  const nodeHeight = Math.max(44, 18 * Math.ceil(longest / Math.max(1, Math.floor((nodeWidth - 16) / 14))) + 16);
  const gap = 32;
  const width = Math.max(232, nodes.length * nodeWidth + (nodes.length - 1) * gap + 16);
  return { nodeWidth, nodeHeight, gap, width };
}

function ArrowDiagram({
  nodes,
  refs,
  active,
  baseline,
  lanes,
  labelSize,
  straightReverse = false,
}: {
  nodes: string[];
  refs: (number | null)[];
  active?: number;
  baseline?: (number | null)[];
  lanes?: { top: number; bottom: number };
  labelSize?: number;
  straightReverse?: boolean;
}) {
  const id = useId();
  const marker = id + "-arrow";
  const highlight = id + "-highlight";
  const { nodeWidth, nodeHeight, gap, width } = pointerDimensions(nodes, labelSize);
  const left = (width - (nodes.length * nodeWidth + (nodes.length - 1) * gap)) / 2;
  const x = (index: number) => left + index * (nodeWidth + gap) + nodeWidth / 2;

  let topLanes = 0;
  let bottomLanes = 0;
  const edges = refs.flatMap((target, source) => {
    if (target === null || target < 0 || target >= nodes.length) return [];
    let lane = 0;
    if (target > source + 1) lane = ++topLanes;
    if (target < source && !straightReverse) lane = ++bottomLanes;
    return [{ source, target, lane }];
  });
  const top = 40 + (lanes?.top ?? topLanes) * 16;
  const bottom = top + nodeHeight;
  const height = bottom + 16 + (lanes?.bottom ?? bottomLanes) * 16;
  const path = ({ source, target, lane }: (typeof edges)[number]) => {
    const from = x(source);
    const to = x(target);
    if (source === target) {
      return `M ${from + 12} ${top} C ${from + 36} ${top - 36}, ${from - 36} ${top - 36}, ${from - 12} ${top - 3}`;
    }
    if (target === source + 1) {
      return `M ${from + nodeWidth / 2} ${top + nodeHeight / 2} H ${to - nodeWidth / 2 - 3}`;
    }
    if (straightReverse && target === source - 1) {
      return `M ${from - nodeWidth / 2} ${top + nodeHeight / 2} H ${to + nodeWidth / 2 + 3}`;
    }
    // Separate above/below routes so opposite arrows remain distinguishable.
    const reverse = target < source;
    const y = reverse ? bottom : top;
    const routeY = reverse ? bottom + lane * 16 : top - 30 - lane * 16;
    const start = from + (reverse ? -12 : 0);
    const end = to + 12;
    return `M ${start} ${y} V ${routeY} H ${end} V ${y + (reverse ? 3 : -3)}`;
  };

  return (
    <div className="inline-visual-drawing" tabIndex={width > 280 ? 0 : undefined} aria-label={width > 280 ? "关系图，可横向滚动" : undefined}>
      <svg
        className="inline-visual-svg"
        viewBox={`0 0 ${width} ${height}`}
        style={{ width, minWidth: Math.ceil(width * (nodes.length === 3 ? .72 : .85)) }}
        aria-hidden="true"
        focusable="false"
      >
        <defs>
          {[marker, highlight].map((markerId, index) => (
            <marker key={markerId} id={markerId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
              <path className={index ? "inline-visual-arrowhead is-active" : "inline-visual-arrowhead"} d="M 0 0 L 10 5 L 0 10 Z" />
            </marker>
          ))}
        </defs>
        {/* Draw highlighted edge last so the current operation is easy to follow. */}
        {[...edges].sort((a, b) => Number(a.source === active) - Number(b.source === active)).map((edge) => (
          <path
            key={edge.source + "-" + edge.target}
            pathLength={1}
            data-edge={`${edge.source}-${edge.target}`}
            className={edge.source === active ? "inline-visual-edge is-active" : "inline-visual-edge"}
            d={path(edge)}
            markerEnd={`url(#${edge.source === active ? highlight : marker})`}
          />
        ))}
        {nodes.map((name, index) => {
          const detached = baseline && isDetached(baseline, refs, index);
          const changed = index === active || (active !== undefined && index === refs[active]);
          return (
            <g key={index} data-node={index} className={`inline-visual-node${changed ? " is-active" : ""}${detached ? " is-detached" : ""}`}>
              <rect x={x(index) - nodeWidth / 2} y={top} width={nodeWidth} height={nodeHeight} rx={9} />
              <foreignObject x={x(index) - nodeWidth / 2 + 6} y={top + 4} width={nodeWidth - 12} height={nodeHeight - 8}>
                <div className="inline-visual-node-label">{name}</div>
              </foreignObject>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

type ComparisonCase = Extract<InlineVisualSpec, { kind: "compare" }>["cases"][number];

// Only reverse the layout when the paired endpoints can be matched exactly.
// Identical qualifiers ("A 的 X" and "B 的 X") preserve the full node labels;
// no token guessing or matching on a common substring.
function areReciprocal(a: ComparisonCase, b: ComparisonCase) {
  if (a.target === b.target || a.subject === a.target || b.subject === b.target) return false;
  if (a.subject === b.target && b.subject === a.target) return true;
  const prefixA = b.target + "的";
  const prefixB = a.target + "的";
  return a.subject.startsWith(prefixA) && b.subject.startsWith(prefixB) &&
    a.subject.length > prefixA.length &&
    a.subject.slice(prefixA.length) === b.subject.slice(prefixB.length);
}

function Comparison({ visual }: { visual: Extract<InlineVisualSpec, { kind: "compare" }> }) {
  const reciprocal = visual.cases.length === 2 && areReciprocal(visual.cases[0], visual.cases[1]);
  const labelSize = reciprocal ? Math.max(...visual.cases.flatMap(item =>
    [item.subject, item.target].map(name => Array.from(name).length))) : undefined;
  return (
    <div className="inline-visual-panels">
      {visual.cases.map((item, index) => {
        const self = item.subject === item.target;
        const reversed = reciprocal && index === 1;
        return (
          <div className="inline-visual-panel" key={index}>
            <div className="inline-visual-panel-title">{item.label}</div>
            <ArrowDiagram nodes={self ? [item.subject] : reversed ? [item.target, item.subject] : [item.subject, item.target]}
              refs={self ? [0] : reversed ? [null, 0] : [1, null]} straightReverse={reversed} labelSize={labelSize} />
            <div className="inline-visual-relation">
              {item.subject} → {item.target}{self ? "（自指）" : ""}
            </div>
            <div className="inline-visual-detail">{item.relation}</div>
          </div>
        );
      })}
    </div>
  );
}

function StepPlayer({ visual }: { visual: StepsSpec }) {
  const count = Math.max(0, ...visual.tracks.map((track) => track.operations.length));
  const { index: step, playing, reduced, select: setStep, togglePlay } = useVisualPlayback(initialStep(visual, count), count);
  const panels = useRef<HTMLDivElement>(null);
  const [panelWidth, setPanelWidth] = useState(0);
  useLayoutEffect(() => {
    const element = panels.current!;
    const update = () => setPanelWidth(element.clientWidth);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  // Keep two routes side by side only when the complete drawings fit at
  // readable scale. Otherwise stack the same synchronized routes.
  const required = 2 * (Math.ceil(pointerDimensions(visual.nodes).width * .85) + 33);
  const stacked = panelWidth > 0 && panelWidth < Math.max(601, required);
  // Reserve the greatest routing space used by either track at any step, so
  // nodes stay in exactly the same locations while comparing the operations.
  const lanes = { top: 0, bottom: 0 };
  for (const track of visual.tracks) {
    for (let index = 0; index <= count; index++) {
      const refs = stateAt(visual.initial, track.operations, index);
      lanes.top = Math.max(lanes.top, refs.filter((target, source) => target !== null && target > source + 1).length);
      lanes.bottom = Math.max(lanes.bottom, refs.filter((target, source) => target !== null && target < source).length);
    }
  }
  const states = visual.tracks.map((track) => stateAt(visual.initial, track.operations, step));
  const differences = visual.nodes.filter((_, index) => new Set(states.map((state) => state[index])).size > 1);
  function handleKeys(event: KeyboardEvent<HTMLButtonElement>, current: number) {
    let next: number;
    if (event.key === "ArrowLeft") next = Math.max(0, current - 1);
    else if (event.key === "ArrowRight") next = Math.min(count, current + 1);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = count;
    else return;
    event.preventDefault();
    setStep(next);
    event.currentTarget.parentElement?.querySelectorAll("button")[next]?.focus();
  }

  return (
    <>
      <div className="inline-visual-step-playback">
        {!reduced && count > 0 && (
          <button type="button" className="inline-visual-scene-play" onClick={togglePlay} aria-label={playing ? "暂停指针步骤" : "播放指针步骤"}>
            <span aria-hidden="true">{playing ? "⏸" : "▶"}</span> {playing ? "暂停" : "播放"}
          </button>
        )}
        {visual.tracks.length > 1 && <span className="inline-visual-step-context">{visual.tracks.length === 2 ? "两种" : `${visual.tracks.length} 种`}方案 · 同一步对照</span>}
        <span className="inline-visual-scene-progress inline-visual-step-position">{step === 0 ? "初始状态" : `第 ${step} 步`} / 共 {count} 步</span>
      </div>
      <div className="inline-visual-controls" role="group" aria-label="选择共同演示步骤">
        {Array.from({ length: count + 1 }, (_, index) => (
          <button type="button" key={index} aria-pressed={step === index} onClick={() => setStep(index)} onKeyDown={(event) => handleKeys(event, index)}>
            {index === 0 ? "初始状态" : `第 ${index} 步`}
          </button>
        ))}
      </div>
      <div ref={panels} className={"inline-visual-panels inline-visual-step-panels" + (stacked ? " is-stacked" : "")} aria-live={playing ? "off" : "polite"} aria-atomic="true">
        {visual.tracks.map((track, index) => {
          const operation = step > 0 ? track.operations[step - 1] : undefined;
          const refs = states[index];
          return (
            <div className="inline-visual-panel" key={index} data-track={index + 1}>
              <div className="inline-visual-panel-title">{track.label}</div>
              <div className="inline-visual-operation">{operation ? operation.label : step === 0 ? "尚未执行" : "已完成，保持当前状态"}</div>
              <ArrowDiagram nodes={visual.nodes} refs={refs} active={operation?.source} baseline={step > 0 ? visual.initial : undefined} lanes={lanes} />
              <div className="inline-visual-state">
                {visual.nodes.map((name, nodeIndex) => {
                  const target = refs[nodeIndex];
                  return (
                    <span key={nodeIndex} className={operation?.source === nodeIndex ? "is-active" : undefined}>
                      {isDetached(visual.initial, refs, nodeIndex)
                        ? `${name}（图中已无连接）`
                        : target === null ? `${name}（未画出指向）` : `${name} → ${visual.nodes[target]}${target === nodeIndex ? "（自指）" : ""}`}
                    </span>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
      {visual.tracks.length > 1 && (
        <div className="inline-visual-takeaway" aria-live="polite">
          <strong>状态对照</strong>
          <span>{differences.length ? `当前指向不同的节点：${differences.join("、")}` : "当前各组的指向一致。"}</span>
        </div>
      )}
    </>
  );
}

function Flow({ visual }: { visual: Extract<InlineVisualSpec, { kind: "flow" }> }) {
  return (
    <ol className="inline-visual-flow" aria-label="流程阶段" role="list">
      {visual.stages.map((stage, index) => (
        <li key={index} className="inline-visual-flow-stage">
          <span className="inline-visual-flow-number">{index + 1}.</span>
          <span>{stage}</span>
          {index < visual.stages.length - 1 && (
            <span className="inline-visual-flow-arrow" aria-hidden="true">→</span>
          )}
        </li>
      ))}
    </ol>
  );
}

function Bars({ visual }: { visual: Extract<InlineVisualSpec, { kind: "bars" }> }) {
  const minimum = Math.min(0, ...visual.series.map(({ value }) => value));
  const maximum = Math.max(0, ...visual.series.map(({ value }) => value));
  // Two finite opposite-sign values can overflow when subtracted. Normalise
  // the scale first in that case, not the text values shown to the reader.
  const scale = Number.isFinite(maximum - minimum) ? 1 : Math.max(-minimum, maximum);
  const range = maximum / scale - minimum / scale;
  const percent = (value: number) => range ? (value / scale - minimum / scale) / range * 100 : 0;
  const zero = percent(0);
  return (
    <div className="inline-visual-bars">
      <ul className="inline-visual-bar-list" aria-label="数值比较" role="list">
        {visual.series.map(({ label, value }, index) => (
          <li className="inline-visual-bar-row" key={index}>
            <div className="inline-visual-bar-label">
              <span>{label}</span>
              <strong>{value} {visual.unit}</strong>
            </div>
            <div className="inline-visual-bar-track" aria-hidden="true">
              <div className={`inline-visual-bar-fill${value < 0 ? " is-negative" : ""}`} style={{ left: `${percent(Math.min(0, value))}%`, width: range ? `${Math.abs(value / scale) / range * 100}%` : "0%" }} />
              {minimum < 0 && <span className="inline-visual-bar-zero" style={{ left: `${zero}%` }} />}
            </div>
          </li>
        ))}
      </ul>
      <div className={`inline-visual-bar-scale${minimum < 0 && maximum > 0 && (zero < 15 || zero > 85) ? " has-offset-zero" : ""}`} aria-hidden="true">
        <span>{minimum}</span>{minimum < 0 && maximum > 0 && <span className="inline-visual-bar-zero-label" style={{ left: `${zero}%` }}>0</span>}<span>{maximum} {visual.unit}</span>
      </div>
    </div>
  );
}

const visualLabels = {
  drawing: "模型示意图",
  position: "位置示意",
  matrix: "形状示意",
  trajectory: "轨迹图",
  scene: "动态图解",
  compare: "对照图解",
  steps: "逐步图解",
  flow: "流程图解",
  bars: "数值比较",
  graph: "关系图解",
  interpretation: "解读关系图",
} satisfies Record<InlineVisualSpec["kind"], string>;

export function InlineVisual({ visual, hideEvidence = false }: { visual: InlineVisualSpec; hideEvidence?: boolean }) {
  return (
    <figure key={JSON.stringify(visual)} className="inline-visual" data-visual-kind={visual.kind} aria-label={visual.question}>
      <figcaption className="inline-visual-caption">
        <div className="inline-visual-kicker">{visualLabels[visual.kind]}</div>
        {visual.kind !== "position" && <div className="inline-visual-question">{visual.kind === "scene" ? <SceneMathText text={visual.question} /> : visual.question}</div>}
      </figcaption>
      {visual.kind === "drawing" ? <div className="inline-visual-model-drawing">
        <img alt={visual.question} src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(visual.svg)}`} />
      </div> :
        visual.kind === "steps" ? <StepPlayer visual={visual} /> :
        visual.kind === "compare" ? <Comparison visual={visual} /> :
        visual.kind === "flow" ? <Flow visual={visual} /> :
        visual.kind === "trajectory" ? <Trajectory visual={visual} /> :
        visual.kind === "matrix" ? <MatrixVisual visual={visual} /> :
        visual.kind === "position" ? <RelativePosition visual={visual} /> :
        visual.kind === "scene" ? <ScenePlayer visual={visual} /> :
        visual.kind === "graph" ? <RelationshipGraph nodes={visual.nodes} edges={visual.edges} evidence={visual.evidence} evidenceSource={visual.evidence_source} /> :
        visual.kind === "interpretation" ? <RelationshipGraph nodes={visual.nodes} edges={visual.edges} interpretation /> : <Bars visual={visual} />}
      {!hideEvidence && visual.kind !== "graph" && visual.kind !== "interpretation" && visual.evidence && (
        <details className="inline-visual-evidence">
          <summary>{visual.evidence_source === "note" ? "查看笔记原句" : "查看材料原句"}</summary>
          <VisualEvidence evidence={visual.evidence} />
        </details>
      )}
    </figure>
  );
}
