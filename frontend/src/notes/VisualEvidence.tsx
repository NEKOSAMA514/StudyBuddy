export type Evidence = string | string[];

export function hasEvidence(evidence: Evidence) {
  return Array.isArray(evidence) ? evidence.some(part => part.trim()) : !!evidence.trim();
}

export function VisualEvidence({ evidence }: { evidence: Evidence }) {
  if (!Array.isArray(evidence)) return <div>{evidence}</div>;
  if (evidence.length === 1) return <div>{evidence[0]}</div>;
  return (
    <div className="inline-visual-evidence-excerpts">
      <div className="inline-visual-evidence-excerpt-count">摘自笔记的 {evidence.length} 处（非连续摘录）</div>
      <div role="list" aria-label="笔记摘录片段">
        {evidence.map((part, index) => <div role="listitem" className="inline-visual-evidence-excerpt" key={index}>{part}</div>)}
      </div>
    </div>
  );
}
