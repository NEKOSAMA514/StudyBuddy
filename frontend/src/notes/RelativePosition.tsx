import type { Evidence } from "./VisualEvidence";
import "../styles/relative-position.css";

type Item = {label:string; position:"above"|"below"|"left"|"right"|"nearer"|"farther"|"near"|"away"; shape:"horizontal"|"vertical"|"cluster"|"unspecified"; evidence:string};
export type PositionSpec = {kind:"position"; question:string; anchor:string; reference:string; observer?:string; items:Item[]; evidence?:Evidence; evidence_source?:"note"|"material"; presentation?:{mode:"replace"|"compare"; source:string}};

export function isPositionSpec(value:PositionSpec):boolean {
  return typeof value.reference === "string" && !!value.reference.trim() && Array.isArray(value.items) && value.items.length >= 2 && value.items.length <= 4 &&
    value.items.every(i => i && typeof i.label === "string" && !!i.label.trim() && ["above","below","left","right","nearer","farther","near","away"].includes(i.position) && ["horizontal","vertical","cluster","unspecified"].includes(i.shape) && typeof i.evidence === "string") &&
    new Set(value.items.map(i=>i.position)).size >= 2 && value.items.some(i=>["nearer","farther"].includes(i.position)) === (typeof value.observer === "string" && !!value.observer.trim());
}

/** Replacement is an optional stricter reading mode, never inferred from an anchor. */
export function positionReplacementSource(value:PositionSpec):string|null {
  const p=value.presentation;
  if (!p || p.mode!=="replace" || typeof p.source!=="string" || p.source!==value.anchor || !isPositionSpec(value) || value.items.length!==2) return null;
  const source=p.source;
  if (!source.trim() || /[\n\r<>{}`*_\[\]\\]/.test(source) || !/[。！？.!?]$/.test(source)) return null;
  // Require both displayed facts, not an arbitrary enclosing paragraph. No
  // sentence or qualifier may be hidden merely because a figure has an anchor.
  const literal=(s:unknown):s is string=>typeof s==="string" && /^[\u4e00-\u9fffA-Za-z0-9_]{1,40}$/.test(s);
  if (!literal(value.reference) || value.observer!==undefined&&!literal(value.observer)) return null;
  const cardinal=`(?:在|位于|处于)${value.reference}(?:的)?(?:正)?`;
  const directions:Partial<Record<Item["position"],string>>={above:cardinal+"(?:上方|上面)",below:cardinal+"(?:下方|下面)",left:cardinal+"(?:左侧|左边|左方)",right:cardinal+"(?:右侧|右边|右方)"};
  if (value.observer) { directions.nearer=`(?:更靠近|更接近|更近于)${value.observer}`; directions.farther=`(?:更远离|更远于)${value.observer}`; }
  const shapes:Partial<Record<Item["shape"],string>>={horizontal:"(?:横向拉长|横向伸长|呈横线|为横线)",vertical:"(?:竖向拉长|竖向伸长|呈竖线|为竖线)"};
  if (!value.items.every((i,n)=>literal(i.label)&&directions[i.position]&&shapes[i.shape]&&new RegExp(`^${i.label}${directions[i.position]}[，,](?:并且|并|且)${shapes[i.shape]}${n===1?"。":"[；。]"}$`).test(i.evidence))) return null;
  if (source!==value.items.map(i=>i.evidence).join("")) return null;
  return source;
}

/** A conditional comparison can use ordinal marks only if its exact, ordered
 * cases remain visible next to the drawing. No general entity renaming. */
export function positionComparisonSource(value:PositionSpec):string|null {
  const p=value.presentation;
  if (!p || p.mode!=="compare" || typeof p.source!=="string" || p.source!==value.anchor || value.evidence_source!=="note" || value.observer || !isPositionSpec(value) || value.items.length!==2 || !/^[\u4e00-\u9fffA-Za-z0-9_]{1,40}$/.test(value.reference)) return null;
  if (!value.items.every(i=>i.shape==="cluster"&&["near","away"].includes(i.position))) return null;
  const reference=value.reference;
  for (const [n,item] of value.items.entries()) {
    const match=item.evidence.match(/^(?:若|如果|当)([^；。！？\n]+?)[，,](?:则|说明|表明|意味着)([^；。！？\n]+)([；。])$/);
    if (!match || match[2]!==item.label || (n===1&&match[3]!=="。") || !/密集|集中|彼此接近/.test(match[1])) return null;
    const direction=item.position==="near" ? `(?:靠近|接近|集中在)${reference}(?:附近)?|${reference}(?:附近|周围)` : `(?:偏离|远离)${reference}`;
    if (!new RegExp(direction).test(match[1])) return null;
  }
  return p.source===value.items.map(i=>i.evidence).join("") ? p.source : null;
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
  return <svg className="position-drawing" viewBox="0 0 180 104" width="180" height="104" role="img" aria-label={`${item.label} ${positionLabel(item.position,referenceLabel ?? reference)}；${reference} 为共用参照`} data-position={item.position}>
    {item.position === "near" || item.position === "away" ? <>
      <circle className="position-zone" cx={refX} cy={refY} r="27"/>
      <circle className="position-zone" cx={refX} cy={refY} r="12"/>
    </> : proximity ? <>
      <path className="position-guide" d="M 18 54 H 168"/>
      <path className="position-guide" d="M 160 50 L 168 54 L 160 58"/>
    </> : <path className="position-guide" d={`M${refX} ${refY} L${x} ${y}`}/>}
    <Mark shape={item.shape} x={x} y={y}/>
    <circle className="position-reference" cx={refX} cy={refY} r={3}/>
  </svg>;
}

export function RelativePosition({visual}:{visual:PositionSpec}) {
  const numbered=!!positionComparisonSource(visual);
  return <div className="relative-position">
    <div className="position-reference-key"><span className="position-key-dot" aria-hidden="true"/><strong>{visual.reference}</strong>{visual.observer && <span>近侧 → {visual.observer}</span>}</div>
    <div className="position-panels">{visual.items.map((item,index)=> <div className="position-panel" key={item.label}>
      <strong>{numbered ? (index===0 ? "第一种" : "第二种") : item.label}</strong>
      <Drawing item={numbered ? {...item,label:index===0 ? "第一种" : "第二种"} : item} reference={visual.reference} observer={visual.observer}/>
    </div>)}</div>
    <div className="position-footnote">{visual.items.some(i=>i.shape==="cluster") ? "范围示意，非实测点" : "非比例、非共同投影"}</div>
  </div>;
}
