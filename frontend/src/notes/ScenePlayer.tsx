import type { KeyboardEvent } from "react";
import type { Evidence } from "./VisualEvidence";
import { useVisualPlayback } from "./useVisualPlayback";
import { SceneMathText } from "./SceneMathText";

export type SceneSpec = {
  kind: "scene";
  anchor: string;
  question: string;
  evidence?: Evidence;
  evidence_source?: "note";
  entities: string[];
  frames: { label: string; evidence: string; states: (string | null)[] }[];
};

// Null is an absence of stated information, never a model-inferred state.
function stateLabel(state: string | null) {
  return state === null ? "未提及" : state;
}

// Direction is only visualised when the stated value itself explicitly gives
// a direction. No numeric magnitude, duration or causal link is inferred.
function statedDirection(state: string | null) {
  const wording = state?.trim().toLowerCase();
  if (wording && /^(?:上升|升高|增加|增大|提高|上涨|增强|increase[sd]?|rises?|higher|rising|increasing)$/.test(wording)) return "up";
  if (wording && /^(?:下降|降低|减少|减小|下跌|减弱|decrease[sd]?|falls?|lower|falling|decreasing)$/.test(wording)) return "down";
  if (wording && /^(?:不变|保持不变|unchanged|no change)$/.test(wording)) return "steady";
  if (wording && /^(?:自发地?)?向左(?:进行|移动|流动)(?:[，,]\s*(?:不能|不可能)(?:自发地?)?向右(?:进行|移动|流动))?$/.test(wording)) return "left";
  if (wording && /^(?:自发地?)?向右(?:进行|移动|流动)(?:[，,]\s*(?:不能|不可能)(?:自发地?)?向左(?:进行|移动|流动))?$/.test(wording)) return "right";
  if (wording && /^(?:达到平衡|处于平衡|平衡|at equilibrium|equilibrium)$/.test(wording)) return "balance";
}

function DirectionIcon({ direction }: { direction: ReturnType<typeof statedDirection> }) {
  if (!direction) return null;
  return <span className={"inline-visual-scene-direction is-" + direction} aria-hidden="true">
    {direction === "up" ? "↑" : direction === "down" ? "↓" : direction === "left" ? "←" : direction === "right" ? "→" : "="}
  </span>;
}

type Direction = NonNullable<ReturnType<typeof statedDirection>>;
type DirectionAxis = "horizontal" | "vertical";

function commonDirection(visual: SceneSpec): { axis: DirectionAxis; directions: Direction[] } | null {
  if (visual.entities.length !== 1) return null;
  const directions = visual.frames.map(frame => statedDirection(frame.states[0]));
  if (!directions.every((direction): direction is Direction => direction !== undefined)) return null;
  if (directions.some(direction => direction === "left" || direction === "right") &&
      directions.every(direction => direction === "left" || direction === "right" || direction === "balance" || direction === "steady")) {
    return { axis: "horizontal", directions };
  }
  if (directions.some(direction => direction === "up" || direction === "down") &&
      directions.every(direction => direction === "up" || direction === "down" || direction === "steady")) {
    return { axis: "vertical", directions };
  }
  return null;
}

const directionPaths = {
  left: "M 98 15 H 12 M 26 4 L 12 15 L 26 26",
  right: "M 2 15 H 88 M 74 4 L 88 15 L 74 26",
  up: "M 15 98 V 12 M 4 26 L 15 12 L 26 26",
  down: "M 15 2 V 88 M 4 74 L 15 88 L 26 74",
} as const;

function DirectionArm({ side, active }: { side: keyof typeof directionPaths; active: boolean }) {
  const vertical = side === "up" || side === "down";
  return <div className={"inline-visual-scene-direction-arm is-" + side} aria-hidden="true" data-active={active}>
    <svg viewBox={vertical ? "0 0 30 100" : "0 0 100 30"}>
      {active && <path className="inline-visual-scene-direction-path" data-direction-path={side}
        d={directionPaths[side]} pathLength={1} />}
    </svg>
  </div>;
}

function DirectionDiagram({ visual, axis, direction, index, playing }: {
  visual: SceneSpec; axis: DirectionAxis; direction: Direction; index: number; playing: boolean;
}) {
  const current = visual.frames[index].states[0];
  const neutral = direction === "balance" || direction === "steady";
  const first = axis === "horizontal" ? "left" : "up";
  const second = axis === "horizontal" ? "right" : "down";
  return (
    <div className="inline-visual-scene-direction-diagram" aria-live={playing ? "off" : "polite"} aria-atomic="true">
      <div className={"inline-visual-scene-direction-stage is-" + axis} data-direction={direction} data-axis={axis}>
        <DirectionArm side={first} active={direction === first} />
        <div className="inline-visual-scene-direction-origin" data-scene-entity={visual.entities[0]}>
          <SceneMathText text={visual.entities[0]} />
          <span className="inline-visual-scene-neutral" aria-hidden="true">{neutral ? "=" : ""}</span>
        </div>
        <DirectionArm side={second} active={direction === second} />
      </div>
      <div className="inline-visual-scene-direction-statement">
        {visual.frames.map((frame, i) => <span className="inline-visual-scene-sizer" key={i} aria-hidden="true"><SceneMathText text={stateLabel(frame.states[0])} /></span>)}
        <strong><SceneMathText text={stateLabel(current)} /></strong>
      </div>
    </div>
  );
}

export function ScenePlayer({ visual }: { visual: SceneSpec }) {
  const { frames, entities } = visual;
  const last = frames.length - 1;
  const { index, playing, reduced, select, togglePlay } = useVisualPlayback(Math.min(1, last), last);
  const previous = frames[Math.max(0, index - 1)];
  const current = frames[index];
  const common = commonDirection(visual);
  const changed = entities.filter((_, i) => index > 0 && previous.states[i] !== null && current.states[i] !== null && previous.states[i] !== current.states[i]);

  function handleKeys(event: KeyboardEvent<HTMLButtonElement>, currentIndex: number) {
    let next: number;
    if (event.key === "ArrowLeft") next = Math.max(0, currentIndex - 1);
    else if (event.key === "ArrowRight") next = Math.min(last, currentIndex + 1);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = last;
    else return;
    event.preventDefault();
    select(next);
    event.currentTarget.parentElement?.querySelectorAll("button")[next]?.focus();
  }

  return (
    <div className="inline-visual-scene">
      <div className="inline-visual-scene-toolbar">
        {!reduced && (
          <button type="button" className="inline-visual-scene-play" onClick={togglePlay} aria-label={playing ? "暂停动态图解" : "播放动态图解"}>
            <span aria-hidden="true">{playing ? "⏸" : "▶"}</span> {playing ? "暂停" : "播放"}
          </button>
        )}
        <div className="inline-visual-scene-progress">{index + 1} / {frames.length}</div>
      </div>
      <div className="inline-visual-scene-timeline" role="group" aria-label="选择观察状态">
        {frames.map((frame, i) => (
          <button type="button" key={i} aria-pressed={i === index} onClick={() => select(i)} onKeyDown={event => handleKeys(event, i)}>
            {common ? (
              <>
                <span className="inline-visual-scene-direction-choice" data-direction-choice={common.directions[i]}><DirectionIcon direction={common.directions[i]} /></span>
                <span className="inline-visual-scene-sr-only">{stateLabel(frame.states[0])}</span>
              </>
            ) : <span className="inline-visual-scene-index">{i + 1}</span>}
            <span><SceneMathText text={frame.label} /></span>
          </button>
        ))}
      </div>
      {common ? <DirectionDiagram visual={visual} axis={common.axis} direction={common.directions[index]} index={index} playing={playing} /> : (
      <div className="inline-visual-scene-board" aria-live={playing ? "off" : "polite"} aria-atomic="true">
        <div className="inline-visual-scene-head">
          <span>对象</span>
          <span className="inline-visual-scene-stage-label">{frames.map((frame, i) => <span className="inline-visual-scene-sizer" key={i} aria-hidden="true"><SceneMathText text={frame.label} /></span>)}<span><SceneMathText text={index ? previous.label : "起始"} /></span></span>
          <span aria-hidden="true" />
          <strong className="inline-visual-scene-stage-label">{frames.map((frame, i) => <span className="inline-visual-scene-sizer" key={i} aria-hidden="true"><SceneMathText text={frame.label} /></span>)}<span><SceneMathText text={current.label} /></span></strong>
        </div>
        {entities.map((entity, i) => {
          const before = index ? previous.states[i] : null;
          const after = current.states[i];
          const known = index > 0 && before !== null && after !== null;
          const change = known && before !== after;
          const direction = statedDirection(after);
          // Invisible copies reserve space for every possible state. The row
          // remains stationary throughout playback, even for longer labels.
          const values = frames.map(frame => frame.states[i]);
          return (
            <div className={"inline-visual-scene-row" + (change ? " is-changed" : "")} data-scene-entity={entity} key={i}>
              <span className="inline-visual-scene-entity"><SceneMathText text={entity} /></span>
              <div className="inline-visual-scene-value is-before">
                {values.map((state, j) => <span className="inline-visual-scene-sizer" key={j} aria-hidden="true"><DirectionIcon direction={statedDirection(state)} /><SceneMathText text={stateLabel(state)} /></span>)}
                <span><DirectionIcon direction={statedDirection(before)} /><SceneMathText text={index === 0 ? "—" : stateLabel(before)} /></span>
              </div>
              <span className="inline-visual-scene-arrow" aria-label={index === 0 ? undefined : change ? "变化" : known ? "不变" : "信息不足"}><span className={change ? "inline-visual-scene-arrow-travel" : undefined} key={index}>{index === 0 ? "•" : change ? "→" : known ? "=" : "?"}</span></span>
              <div className="inline-visual-scene-value is-after">
                {values.map((state, j) => <span className="inline-visual-scene-sizer" key={j} aria-hidden="true"><DirectionIcon direction={statedDirection(state)} /><SceneMathText text={stateLabel(state)} /></span>)}
                <span className={change ? "inline-visual-scene-arrive" : undefined} key={after}>
                  <DirectionIcon direction={direction} /><SceneMathText text={stateLabel(after)} />
                </span>
              </div>
            </div>
          );
        })}
        <div className="inline-visual-scene-caption">
          <SceneMathText text={index === 0 ? "第一项观察" : changed.length ? "相较上一项，明确变化：" + changed.join("、") : "未观察到明确变化"} />
        </div>
      </div>
      )}
      <details className="inline-visual-evidence inline-visual-scene-evidence">
        <summary>查看当前观察依据</summary>
        <div><strong>{visual.evidence_source === "note" ? "笔记原句" : "材料原句"}</strong><div>{current.evidence}</div></div>
      </details>
    </div>
  );
}
