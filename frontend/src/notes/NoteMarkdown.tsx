import { Children, isValidElement, createContext, useContext, useId, useRef, type ComponentPropsWithoutRef, type ReactNode, type MouseEvent } from "react";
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
import { markdownAnchors } from "./markdownAnchors";

const videoTime = /^#video-time-(\d+(?:\.\d+)?)$/;
const HeadingTools = createContext<{ action?: (index: number) => ReactNode; separateTime: boolean }>({ separateTime: false });
// 只为已编号的正文二级标题附加重点操作，脚注生成标题保持原样。
function Subheading({ node, children, ...props }: ComponentPropsWithoutRef<"h2"> & ExtraProps) {
  const { action, separateTime } = useContext(HeadingTools);
  const index = Number(node?.properties.dataNoteHeading);
  const mark = action && index > 0 ? action(index) : null;
  if (separateTime && node?.position) {
    // Move only the trailing playback link; leave other heading links and the source Markdown alone.
    const parts = Children.toArray(children);
    const tail = parts.at(-1);
    const time = parts.length > 1 && isValidElement<{ href?: string }>(tail) && videoTime.test(tail.props.href || "") ? tail : null;
    return <div className="note-heading note-subheading">
      <h2 {...props}>{time ? parts.slice(0, -1) : children}</h2>
      {(time || mark) && <div className="note-subheading-actions">{time}{mark}</div>}
    </div>;
  }
  const heading = <h2 {...props}>{children}</h2>;
  return mark ? <div className="note-heading">{heading}{mark}</div> : heading;
}

// 统一渲染 Markdown、公式和代码，局部锚点隔离，来源链接交给领域回调。
export default function NoteMarkdown({ children, onTimeJump, onSourceJump, density = "body", headingOffset = 0, headingAction, separateHeadingTime = false }: {
  children: string; onTimeJump?: (seconds: number) => void; density?: "body" | "source";
  onSourceJump?: (id: string) => void;
  headingOffset?: number;
  separateHeadingTime?: boolean;
  headingAction?: (index: number) => ReactNode;
}) {
  const prefix = `markdown-${useId()}-`;
  const root = useRef<HTMLDivElement>(null);
  function navigate(event: MouseEvent<HTMLAnchorElement>) {
    event.preventDefault();
    const fragment = event.currentTarget.getAttribute("href")!.slice(1);
    const time = videoTime.exec("#" + fragment);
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
    <HeadingTools.Provider value={{ action: headingAction, separateTime: separateHeadingTime }}><Markdown
    remarkPlugins={[[remarkGfm, { singleTilde: false }], remarkCjkFriendly, remarkMath]}
    rehypePlugins={[[rehypeKatex, { trust: false, maxSize: 10 }], [rehypeHighlight, { detect: false }], markdownAnchors(prefix, !!headingAction, headingOffset)]}
    skipHtml
    disallowedElements={["img"]}
    components={{
      h2: Subheading,
      pre: ({ node: _node, ...props }) => <CodeBlock {...props} />,
      table: ({ children }) => <div className="markdown-table"><table>{children}</table></div>,
      input: ({ checked }) => <input type="checkbox" checked={!!checked} disabled aria-label={checked ? "已完成" : "未完成"} />,
      a: ({ node: _node, children, href, ...props }) => href?.startsWith("#")
        ? <a {...props} href={href} className={onSourceJump && href.startsWith("#document-unit-") ? "note-source-link" : props.className} onClick={navigate}>{children}</a>
        : <a {...props} href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
    }}
  >{children}</Markdown></HeadingTools.Provider></div></div>;
}
