import { useId, useRef, type ReactNode, type MouseEvent } from "react";
import Markdown from "react-markdown";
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
import { HeadingToolsContext, MarkdownHeading, videoTimeSeconds } from "./MarkdownHeading";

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
    const time = videoTimeSeconds("#" + fragment);
    if (onTimeJump && time !== undefined) {
      onTimeJump(time);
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
    <HeadingToolsContext.Provider value={{ mark: headingAction, jump: separateHeadingTime ? onTimeJump : undefined }}><Markdown
    remarkPlugins={[[remarkGfm, { singleTilde: false }], remarkCjkFriendly, remarkMath]}
    rehypePlugins={[[rehypeKatex, { trust: false, maxSize: 10 }], [rehypeHighlight, { detect: false }], markdownAnchors(prefix, !!headingAction, headingOffset)]}
    skipHtml
    disallowedElements={["img"]}
    components={{
      h1: MarkdownHeading, h2: MarkdownHeading, h3: MarkdownHeading,
      h4: MarkdownHeading, h5: MarkdownHeading, h6: MarkdownHeading,
      pre: ({ node: _node, ...props }) => <CodeBlock {...props} />,
      table: ({ children }) => <div className="markdown-table"><table>{children}</table></div>,
      input: ({ checked }) => <input type="checkbox" checked={!!checked} disabled aria-label={checked ? "已完成" : "未完成"} />,
      a: ({ node: _node, children, href, ...props }) => href?.startsWith("#")
        ? <a {...props} href={href} className={onSourceJump && href.startsWith("#document-unit-") ? "note-source-link" : props.className} onClick={navigate}>{children}</a>
        : <a {...props} href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
    }}
  >{children}</Markdown></HeadingToolsContext.Provider></div></div>;
}
