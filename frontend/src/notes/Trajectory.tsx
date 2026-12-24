import { useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import type { Evidence } from "./VisualEvidence";
import "../styles/trajectory.css";

export type TrajectoryPoint = {
  phase: string;
  label: string;
  move: "start" | "up" | "down" | "flat";
  status: "observed" | "goal";
  evidence: string;
};

export type TrajectorySpec = {
  kind: "trajectory";
  mode: "process" | "trend";
  anchor: string;
  question: string;
  evidence?: Evidence;
  evidence_source?: "note" | "material";
  axis: string;
  points: TrajectoryPoint[];
};

export function isTrajectorySpec(value: TrajectorySpec): boolean {
  return (value.mode === "process" || value.mode === "trend") &&
    typeof value.axis === "string" && !!value.axis.trim() &&
    Array.isArray(value.points) && value.points.length >= 2 && value.points.length <= 6 &&
    value.points.every((point, index) => point &&
      typeof point.phase === "string" && !!point.phase.trim() &&
      typeof point.label === "string" && !!point.label.trim() &&
      typeof point.evidence === "string" && !!point.evidence.trim() &&
      (index === 0 ? point.move === "start" && point.status === "observed" :
        (value.mode === "process" ? point.move === "flat" : ["up", "down", "flat"].includes(point.move)) &&
        (point.status === "observed" || (point.status === "goal" && index === value.points.length - 1))));
}

const movements = { start: "起点", up: "上升", down: "下降", flat: "持平" } as const;

// Events sit next to their nodes; phases group consecutive events. A process
// has no high/low dimension, whereas a trend's vertical movement is qualitative.
// Both use existing reader theme tokens and dash/shape/text for goals.
export function Trajectory({ visual }: { visual: TrajectorySpec }) {
  const { points, mode } = visual;
  const trend = mode === "trend";
  const plot = useRef<HTMLDivElement>(null);
  const [clearance, setClearance] = useState(64);
  useLayoutEffect(() => {
    const root = plot.current!;
    const labels = root.querySelectorAll(".trajectory-event");
    const update = () => {
      const height = Math.ceil(Math.max(0, ...Array.from(labels, label => label.getBoundingClientRect().height)));
      setClearance(Math.max(30, height + (trend ? 2 : 12)));
    };
    update();
    const observer = new ResizeObserver(update);
    labels.forEach(label => observer.observe(label));
    return () => observer.disconnect();
  }, [trend]);
  let position = 0;
  const levels = points.map(({ move }) => {
    position += move === "up" ? 1 : move === "down" ? -1 : 0;
    return position;
  });
  const min = Math.min(...levels);
  const max = Math.max(...levels);
  // Equal steps encode direction only, not measured magnitude. Process points
  // are always co-linear regardless of the move (no invented emotional score).
  const plotted = levels.map((level, index) => ({
    x: (index + .5) / points.length * 100,
    y: trend ? 50 - (level - (min + max) / 2) / Math.max(2, max - min) * 68 : 50,
  }));
  const groups: { phase: string; count: number }[] = [];
  for (const { phase } of points) {
    const preceding = groups.at(-1);
    if (preceding?.phase === phase) preceding.count++;
    else groups.push({ phase, count: 1 });
  }
  const draw = (vertical: boolean) => (
    <svg className={`trajectory-lines ${vertical ? "is-vertical" : "is-horizontal"}`}
      viewBox="0 0 100 100" preserveAspectRatio="none" focusable="false" aria-hidden="true">
      {plotted.slice(1).map((point, index) => {
        const previous = plotted[index];
        const goal = points[index + 1].status === "goal";
        return <line key={index} data-trajectory-segment={index} className={goal ? "is-goal" : undefined}
          x1={vertical ? 100 - previous.y : previous.x} y1={vertical ? previous.x : previous.y}
          x2={vertical ? 100 - point.y : point.x} y2={vertical ? point.x : point.y}
          vectorEffect="non-scaling-stroke"/>;
      })}
    </svg>
  );

  return (
    <div className={`inline-visual-trajectory is-${mode}`} data-trajectory-mode={mode}>
      <div className="trajectory-meta">
        <strong>{visual.axis}</strong>
        <span>{trend ? "定性走势 · 仅表示方向，不表示幅度" : "阶段过程 · 按先后顺序，不表示高低"}</span>
      </div>
      <div className="trajectory-legend">
        <span><i aria-hidden="true" />已发生</span>
        {points.some(({status}) => status === "goal") && <span><i className="is-goal" aria-hidden="true" />未实现目标</span>}
      </div>
      <div className="trajectory-plot-shell" style={{paddingBlock: clearance}}>
        <div className="trajectory-plot" ref={plot}>
          {draw(false)}
          {draw(true)}
          <ol className="trajectory-points" aria-label="轨迹阶段" role="list">
            {points.map((point, index) => {
              const {x, y} = plotted[index];
              const below = trend ? point.move === "down" || (points[index + 1]?.move === "up" && point.move !== "up") : index % 2 === 1;
              return (
                <li key={index} className={`trajectory-point${below ? " is-below" : ""}${point.status === "goal" ? " is-goal" : ""}`}
                  style={{left: `${x}%`, top: `${y}%`, width: `${100 / points.length}%`}}>
                  <span className="trajectory-marker" data-trajectory-point={index} style={{"--point-level": (100 - y) / 100} as CSSProperties} aria-hidden="true" />
                  <div className="trajectory-event">
                    <span className={`trajectory-event-phase${points[index - 1]?.phase === point.phase ? " is-repeated" : ""}`}>{point.phase}</span>
                    <strong>{point.label}</strong>
                    {point.status === "goal" && <span className="trajectory-goal-label">未实现目标</span>}
                    <span className="trajectory-sr-only">{trend ? movements[point.move] + "，" : ""}{point.status === "observed" ? "已发生" : ""}</span>
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
      </div>
      <div className="trajectory-groups" style={{gridTemplateColumns: `repeat(${points.length}, minmax(0, 1fr))`}} aria-hidden="true">
        {groups.map(({phase, count}, index) => (
          <strong key={index} style={{gridColumn: `span ${count}`}} className={count > 1 ? "is-group" : undefined}>{phase}</strong>
        ))}
      </div>
      <div className="trajectory-mobile-direction" aria-hidden="true">{trend ? "由上至下为先后顺序，向右表示上升" : "由上至下为先后顺序"}</div>
    </div>
  );
}
