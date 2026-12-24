import { Children, cloneElement, createContext, isValidElement, useContext, useId, useRef, useState, type ComponentPropsWithoutRef, type ReactNode, type MouseEvent } from "react";
import Markdown, { type ExtraProps } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkCjkFriendly from "remark-cjk-friendly/parseOnly";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import rehypeHighlight from "rehype-highlight";
import "katex/contrib/mhchem";
import "katex/dist/katex.min.css";
import "../styles/markdown.css";
import { CodeBlock } from "./CodeBlock";
import { InlineVisual, type InlineVisualSpec } from "./InlineVisual";
import { isTrajectorySpec } from "./Trajectory";
import { isMatrixSpec } from "./MatrixVisual";
import { isPositionSpec, positionReplacementSource, type PositionSpec } from "./RelativePosition";
import { inlineVisualAnchors, markdownAnchors } from "./markdownAnchors";

type MarkdownTools = { mark?: (index: number) => ReactNode; jump?: (seconds: number) => void; visuals?: InlineVisualSpec[] };
const MarkdownToolsContext = createContext<MarkdownTools>({});
const videoTimeLink = /^#video-time-(\d+(?:\.\d+)?)$/;

// 标题中的回看链接也可能被加粗等行内元素包住。仅移出视频时间，保留其他 Markdown。
function splitHeadingTimes(children: ReactNode, times: { seconds: number; label: ReactNode }[]): ReactNode {
  return Children.map(children, child => {
    if (!isValidElement<{ href?: string; children?: ReactNode }>(child)) return child;
    const { href, children: inner } = child.props;
    const match = typeof href === "string" && videoTimeLink.exec(href);
    if (match && Number.isFinite(Number(match[1]))) {
      times.push({ seconds: Number(match[1]), label: inner });
      return null;
    }
    return inner == null ? child : cloneElement(child, {}, splitHeadingTimes(inner, times));
  });
}

// Keep the figure component type stable when the library polls or the reader re-renders.
function PositionAlternate({visual,source}:{visual:PositionSpec;source:string}) {
  const [showOriginal,setShowOriginal]=useState(false);
  const target=useId();
  return <div className="inline-visual-alternate">
    <div id={target}>{showOriginal ? <p className="inline-visual-original">{source}</p> : <InlineVisual visual={visual} hideEvidence />}</div>
    <button type="button" className="inline-visual-alternate-toggle" aria-controls={target} aria-pressed={showOriginal} onClick={()=>setShowOriginal(v=>!v)}>{showOriginal ? "看图" : "查看这两句原文"}</button>
  </div>;
}
function MarkdownFigure({ node }: ExtraProps) {
  const { visuals } = useContext(MarkdownToolsContext);
  const visual = visuals?.[Number(node?.properties.dataInlineVisual)];
  if (visual?.kind === "drawing") return typeof visual.svg === "string" && visual.svg.trim() ? <InlineVisual visual={visual} /> : null;
  if (visual?.kind === "trajectory") return isTrajectorySpec(visual) ? <InlineVisual visual={visual} /> : null;
  if (visual?.kind === "matrix") return isMatrixSpec(visual) ? <InlineVisual visual={visual} /> : null;
  if (visual?.kind === "position") {
    if (node?.properties.dataVisualReplacement) {
      const source=positionReplacementSource(visual);
      return source ? <PositionAlternate key={source} visual={visual} source={source} /> : null;
    }
    return isPositionSpec(visual) ? <InlineVisual visual={visual} /> : null;
  }
  return visual && (visual.kind === "steps" || visual.kind === "compare" || visual.kind === "flow" || visual.kind === "bars" || visual.kind === "graph" || visual.kind === "interpretation" || visual.kind === "scene") ? <InlineVisual visual={visual} /> : null;
}

function MarkdownHeading({ node, children, ...props }: ComponentPropsWithoutRef<"h2"> & ExtraProps) {
  const { mark, jump } = useContext(MarkdownToolsContext);
  const Tag = node!.tagName as "h1" | "h2" | "h3" | "h4" | "h5" | "h6";
  const index = Number(node?.properties.dataNoteHeading);
  const action = index > 0 ? mark?.(index) : undefined;
  const times: { seconds: number; label: ReactNode }[] = [];
  const label = jump && node?.position ? splitHeadingTimes(children, times) : children;
  const heading = <Tag {...props}>{label}</Tag>;
  if (jump && (times.length || action || (Tag === "h2" && node?.position))) return <div className={Tag === "h2" ? "note-heading note-subheading video-heading-row" : "video-heading-row"}>
    {heading}
    {(times.length > 0 || action) && <div className="chapter-meta">
      {!!times.length && <div className="note-time-ranges">{times.map(({ seconds, label }, i) =>
        <button key={i} type="button" className="time-button" onClick={() => jump(seconds)}>{label}</button>)}</div>}
      {action}
    </div>}
  </div>;
  return action ? <div className="note-heading">{heading}{action}</div> : heading;
}

// 统一渲染 Markdown、公式和代码，局部锚点隔离，来源链接交给领域回调。
export default function NoteMarkdown({ children, onTimeJump, onSourceJump, density = "body", headingOffset = 0, headingAction, separateHeadingTime = false, visuals }: {
  children: string; onTimeJump?: (seconds: number) => void; density?: "body" | "source";
  onSourceJump?: (id: string) => void;
  visuals?: InlineVisualSpec[];
  headingOffset?: number;
  separateHeadingTime?: boolean;
  headingAction?: (index: number) => ReactNode;
}) {
  const prefix = `markdown-${useId()}-`;
  const root = useRef<HTMLDivElement>(null);
  function navigate(event: MouseEvent<HTMLAnchorElement>) {
    event.preventDefault();
    const fragment = event.currentTarget.getAttribute("href")!.slice(1);
    const time = videoTimeLink.exec("#" + fragment);
    if (onTimeJump && time && Number.isFinite(Number(time[1]))) {
      onTimeJump(Number(time[1]));
      return;
    }
    const source = /^document-unit-(D[1-9]\d*)$/.exec(fragment);
    if (onSourceJump && source) {
      onSourceJump(source[1]);
      return;
    }
    let target = document.getElementById(fragment);
    if (!target) {
      try { target = document.getElementById(decodeURIComponent(fragment)); } catch { return; }
    }
    if (!target || !root.current?.contains(target)) return;
    target.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    if (!target.hasAttribute("tabindex")) target.tabIndex = -1;
    target.focus({ preventScroll: true });
  }
  return <div className="note-markdown" data-density={density}><div className="markdown-content" ref={root}>
    <MarkdownToolsContext.Provider value={{ visuals, mark: headingAction, jump: separateHeadingTime ? onTimeJump : undefined }}><Markdown
    remarkPlugins={[[remarkGfm, { singleTilde: false }], remarkCjkFriendly, remarkMath]}
    rehypePlugins={[[rehypeKatex, { trust: false, maxSize: 10 }], [rehypeHighlight, { detect: false }], markdownAnchors(prefix, !!headingAction, headingOffset), ...(visuals?.length ? [inlineVisualAnchors(children, visuals)] : [])]}
    skipHtml
    disallowedElements={["img"]}
    components={{
      h1: MarkdownHeading, h2: MarkdownHeading, h3: MarkdownHeading,
      h4: MarkdownHeading, h5: MarkdownHeading, h6: MarkdownHeading,
      figure: MarkdownFigure,
      pre: ({ node: _node, ...props }) => <CodeBlock {...props} />,
      table: ({ children }) => <div className="markdown-table"><table>{children}</table></div>,
      input: ({ checked }) => <input type="checkbox" checked={!!checked} disabled aria-label={checked ? "已完成" : "未完成"} />,
      a: ({ node: _node, children, href, ...props }) => href?.startsWith("#")
        ? <a {...props} href={href} className={onSourceJump && href.startsWith("#document-unit-") ? "note-source-link" : props.className} onClick={navigate}>{children}</a>
        : <a {...props} href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
    }}
  >{children}</Markdown></MarkdownToolsContext.Provider></div></div>;
}
