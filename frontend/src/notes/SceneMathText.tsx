import { Fragment } from "react";
import katex from "katex";
import "katex/dist/katex.min.css";

// A bare label must carry a genuine TeX mathematical marker. In particular,
// normal words, snake_case names, and plain symbols like API or CPU are text.
function isBareFormula(value: string) {
  const marker = /\\[A-Za-z]+|[_^](?:\{[^{}]+\}|\\[A-Za-z]+|[0-9\u2200-\u22ff])/;
  if (!marker.test(value)) return false;
  if (!/^[A-Za-z0-9\\{}_^+\-=().,<>|/\[\]\s\u0370-\u03ff\u2200-\u22ff\u00b0-\u00b9]+$/.test(value)) return false;
  const words = value.replace(/\\[A-Za-z]+/g, "").match(/[A-Za-z]+/g) || [];
  return words.every(word => word.length <= 2);
}

function Formula({ value, original }: { value: string; original: string }) {
  try {
    // Only use KaTeX-produced markup, never model-supplied HTML. No trusted
    // commands, URLs or macro expansion beyond a small bounded limit.
    const html = katex.renderToString(value, {
      displayMode: false, throwOnError: true, trust: false, maxSize: 10, maxExpand: 100,
    });
    return <span className="inline-visual-scene-math" dangerouslySetInnerHTML={{ __html: html }} />;
  } catch {
    return <>{original}</>;
  }
}

export function SceneMathText({ text }: { text: string }) {
  if (isBareFormula(text)) return <Formula value={text} original={text} />;
  // Explicit inline TeX may be embedded in prose. A bare math token must
  // independently satisfy the conservative predicate above.
  const tokens = /\\\((.+?)\\\)|\$([^$\n]+)\$|[A-Za-z\\][A-Za-z0-9\\{}_^\u0370-\u03ff\u2200-\u22ff]*/g;
  const parts = [];
  let end = 0;
  for (const match of text.matchAll(tokens)) {
    const explicit = match[1] ?? match[2];
    // The dollar pair is often currency: only accept explicit math syntax or
    // a short single math variable inside it; otherwise retain the raw text.
    const value = explicit !== undefined
      ? (match[1] !== undefined || isBareFormula(explicit) || (/^[A-Za-z](?:[_^][A-Za-z0-9]+)?$/.test(explicit.trim()) || /^[A-Za-z0-9.]+(?:\s*[=+\-*/<>]\s*[A-Za-z0-9.]+)+$/.test(explicit.trim())) ? explicit : undefined)
      : isBareFormula(match[0]) ? match[0] : undefined;
    if (value === undefined) continue;
    // Do not interpret a TeX-like substring inside a path or identifier.
    if (explicit === undefined && (/[A-Za-z0-9_:\\/]/.test(text.charAt(match.index - 1)) ||
      /[A-Za-z0-9_:\\/]/.test(text.charAt(match.index + match[0].length)))) continue;
    if (match.index > end) parts.push(<Fragment key={"text-" + end}>{text.slice(end, match.index)}</Fragment>);
    parts.push(<Formula key={"math-" + match.index} value={value} original={match[0]} />);
    end = match.index + match[0].length;
  }
  if (!parts.length) return <>{text}</>;
  if (end < text.length) parts.push(<Fragment key={"text-" + end}>{text.slice(end)}</Fragment>);
  return <>{parts}</>;
}
