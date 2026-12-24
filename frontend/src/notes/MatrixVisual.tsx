import type { Evidence } from "./VisualEvidence";
import "../styles/matrix-visual.css";

type Operation = { label: string; mode: "preserve" | "collapse_rows" | "collapse_columns"; evidence: string };
export type MatrixSpec = {
  kind: "matrix";
  anchor: string;
  question: string;
  evidence?: Evidence;
  evidence_source?: "note" | "material";
  input: string;
  rows: number;
  columns: number;
  operations: Operation[];
};

export function isMatrixSpec(value: MatrixSpec): boolean {
  const dimension = (n: number) => Number.isInteger(n) && n >= 2 && n <= 100000;
  return typeof value.input === "string" && !!value.input.trim() && dimension(value.rows) && dimension(value.columns) &&
    Array.isArray(value.operations) && value.operations.length >= 1 && value.operations.length <= 2 &&
    value.operations.every(op => op && typeof op.label === "string" && !!op.label.trim() &&
      typeof op.evidence === "string" && !!op.evidence.trim() && ["preserve", "collapse_rows", "collapse_columns"].includes(op.mode)) &&
    new Set(value.operations.map(op => op.mode)).size === value.operations.length && value.operations.some(op => op.mode !== "preserve");
}

// Null is an explicit omission, not a fictitious item or a measured value.
const sample = (n: number): (number | null)[] => n <= 5 ? Array.from({length: n}, (_, i) => i) : [0, 1, null, n - 1];
const cell = 19;
const gap = 32;

function Grid({rows, columns, x, y, output = false}: {rows: (number | null)[]; columns: (number | null)[]; x: number; y: number; output?: boolean}) {
  return <g className={output ? "matrix-grid is-output" : "matrix-grid"} data-array={output ? "output" : "input"}>
    {rows.flatMap((r, i) => columns.map((c, j) => {
      const left = x + j * cell, top = y + i * cell;
      return r === null || c === null ?
        <text key={`${i}-${j}`} x={left + cell/2} y={top + cell/2 + 3} className="matrix-omitted">{r === null && c === null ? "⋱" : r === null ? "⋮" : "…"}</text> :
        <rect key={`${i}-${j}`} x={left + 1} y={top + 1} width={cell-2} height={cell-2} rx={2} data-row={r} data-column={c} />;
    }))}
  </g>;
}

function Diagram({rows, columns, mode}: {rows: number; columns: number; mode: Operation["mode"]}) {
  const rr = sample(rows), cc = sample(columns);
  const w = cc.length * cell;
  const h = rr.length * cell;
  const vertical = mode === "collapse_rows";
  const preserve = mode === "preserve";
  const width = vertical ? w : w + gap + (preserve ? w : cell);
  const height = vertical ? h + gap + cell : h;
  const x = 4, y = 4;
  const shape = preserve ? `${rows}×${columns}` : `${vertical ? columns : rows} 个结果`;
  const line = (cx: number, cy: number, ex: number, ey: number, key: number) =>
    <g key={key} className="matrix-mapping">
      <line x1={cx} y1={cy} x2={ex} y2={ey} />
      <path d={vertical ? `M${ex-3} ${ey-4} L${ex} ${ey} L${ex+3} ${ey-4}` : `M${ex-4} ${ey-3} L${ex} ${ey} L${ex-4} ${ey+3}`} />
    </g>;
  return <svg className="matrix-diagram" viewBox={`0 0 ${width+8} ${height+8}`} width={width+8} height={height+8}
    role="img" aria-label={`${rows}×${columns} → ${shape}，${preserve ? "格子一一对应" : vertical ? "同列对齐" : "同行对齐"}`} data-mode={mode}>
    <Grid rows={rr} columns={cc} x={x} y={y} />
    {preserve ? line(x+w+3, y+h/2, x+w+gap-3, y+h/2, 0) :
      vertical ? cc.map((c,j) => c === null ? null : line(x+(j+.5)*cell,y+h+3,x+(j+.5)*cell,y+h+gap-3,j)) :
        rr.map((r,i) => r === null ? null : line(x+w+3,y+(i+.5)*cell,x+w+gap-3,y+(i+.5)*cell,i))}
    <Grid rows={vertical ? [0] : rr} columns={preserve || vertical ? cc : [0]}
      x={vertical ? x : x+w+gap} y={vertical ? y+h+gap : y} output />
  </svg>;
}

export function MatrixVisual({visual}: {visual: MatrixSpec}) {
  const {input, rows, columns, operations} = visual;
  return <div className="matrix-visual">
    <div className="matrix-source-label">{input} <strong>{rows} × {columns}</strong></div>
    <div className="matrix-operations">
      {operations.map(op => {
        const preserve = op.mode === "preserve";
        const vertical = op.mode === "collapse_rows";
        return <div className="matrix-operation" key={op.mode}>
          <div className="matrix-operation-label">{op.label}</div>
          <Diagram rows={rows} columns={columns} mode={op.mode} />
          <div className="matrix-result"><span>{preserve ? "形状不变" : vertical ? "每列一个结果" : "每行一个结果"}</span>
            <strong>{preserve ? `${rows} × ${columns}` : `${vertical ? columns : rows} 项`}</strong></div>
        </div>;
      })}
    </div>
    {(rows > 5 || columns > 5) && <div className="matrix-ellipsis">… 表示中间位置省略，尺寸按原文。</div>}
  </div>;
}
