import type { Evidence } from "./VisualEvidence";
import "../styles/relative-position.css";

type Item = {label:string; position:"above"|"below"|"left"|"right"|"nearer"|"farther"|"near"|"away"; shape:"horizontal"|"vertical"|"cluster"|"unspecified"; evidence:string};
export type PositionSpec = {kind:"position"; question:string; anchor:string; reference:string; observer?:string; items:Item[]; evidence?:Evidence; evidence_source?:"note"|"material"};

export function isPositionSpec(value:PositionSpec):boolean {
  return typeof value.reference === "string" && !!value.reference.trim() && Array.isArray(value.items) && value.items.length >= 2 && value.items.length <= 4 &&
    value.items.every(i => i && typeof i.label === "string" && !!i.label.trim() && ["above","below","left","right","nearer","farther","near","away"].includes(i.position) && ["horizontal","vertical","cluster","unspecified"].includes(i.shape) && typeof i.evidence === "string") &&
    new Set(value.items.map(i=>i.position)).size >= 2 && value.items.some(i=>["nearer","farther"].includes(i.position)) === (typeof value.observer === "string" && !!value.observer.trim());
}

const labels = {above:"在上方",below:"在下方",left:"在左侧",right:"在右侧",nearer:"更靠近",farther:"更远离",near:"接近",away:"偏离"};
function positionLabel(position:Item["position"],reference:string) {
  if (["above","below","left","right"].includes(position)) return `在${reference}${labels[position].slice(1)}`;
  return labels[position]+reference;
}

function Mark({shape,x,y}:{shape:Item["shape"];x:number;y:number}) {
  if (shape === "cluster") return <ellipse className="position-cluster" cx={x} cy={y} rx={15} ry={12}/>;
  if (shape === "horizontal") return <line className="position-shape" x1={x-12} x2={x+12} y1={y} y2={y}/>;
  if (shape === "vertical") return <line className="position-shape" x1={x} x2={x} y1={y-12} y2={y+12}/>;
  return <circle className="position-mark" cx={x} cy={y} r={5}/>;
}

function Drawing({item,reference,observer}:{item:Item;reference:string;observer?:string}) {
  const proximity = item.position === "nearer" || item.position === "farther";
  const refX = proximity ? 82 : 80, refY = 54;
  const coordinates:Record<Item["position"],[number,number]> = {above:[80,21],below:[80,87],left:[35,54],right:[125,54],near:[80,54],away:[125,54],nearer:[126,54],farther:[38,54]};
  const [x,y] = coordinates[item.position];
  const referenceLabel = proximity ? observer : reference;
  return <svg className="position-drawing" viewBox="0 0 200 110" width="200" height="110" role="img" aria-label={`${item.label} ${positionLabel(item.position,referenceLabel ?? reference)}；${reference} 为共用参照`} data-position={item.position}>
    {item.position === "near" || item.position === "away" ? <>
      <circle className="position-zone" cx={refX} cy={refY} r="27"/>
      <circle className="position-zone" cx={refX} cy={refY} r="12"/>
    </> : proximity ? <>
      <path className="position-guide" d="M 18 54 H 168"/>
      <text className="position-direction" x="135" y="36">近侧 →</text>
    </> : <path className="position-guide" d={`M${refX} ${refY} L${x} ${y}`}/>}
    <Mark shape={item.shape} x={x} y={y}/>
    <circle className="position-reference" cx={refX} cy={refY} r={3}/>
    <text className="position-ref-label" x={refX} y={item.position === "below" ? refY-9 : refY+17}>参照</text>
  </svg>;
}

export function RelativePosition({visual}:{visual:PositionSpec}) {
  return <div className="relative-position">
    <div className="position-reference-key">参照：<strong>{visual.reference}</strong>{visual.observer && <span>远近比较对象：{visual.observer}</span>}</div>
    <div className="position-panels">{visual.items.map(item=> <div className="position-panel" key={item.label}>
      <strong>{item.label}</strong>
      <Drawing item={item} reference={visual.reference} observer={visual.observer}/>
      <span>{positionLabel(item.position,["nearer","farther"].includes(item.position) ? visual.observer ?? visual.reference : visual.reference)}</span>
    </div>)}</div>
    <div className="position-footnote">同一参照；仅示意相对位置{visual.items.some(i=>i.shape==="cluster") ? "与集中范围（不是测量点）" : "与原文明示形状"}，不表示距离或共同投影。</div>
  </div>;
}
