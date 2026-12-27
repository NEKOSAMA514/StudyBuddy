import { Children, cloneElement, createContext, isValidElement, useContext, type ComponentPropsWithoutRef, type ReactNode } from "react";
import type { ExtraProps } from "react-markdown";

type HeadingTools = { mark?: (index: number) => ReactNode; jump?: (seconds: number) => void };
export const HeadingToolsContext = createContext<HeadingTools>({});

export function videoTimeSeconds(href: string | undefined) {
  const match = typeof href === "string" && /^#video-time-(\d+(?:\.\d+)?)$/.exec(href);
  if (!match) return undefined;
  const seconds = Number(match[1]);
  return Number.isFinite(seconds) ? seconds : undefined;
}

// 标题中的回看链接也可能被加粗等行内元素包住。仅移出视频时间，保留其他 Markdown。
function splitHeadingTimes(children: ReactNode, times: { seconds: number; label: ReactNode }[]): ReactNode {
  return Children.map(children, child => {
    if (!isValidElement<{ href?: string; children?: ReactNode }>(child)) return child;
    const { href, children: inner } = child.props;
    const seconds = videoTimeSeconds(href);
    if (seconds !== undefined) {
      times.push({ seconds, label: inner });
      return null;
    }
    return inner == null ? child : cloneElement(child, {}, splitHeadingTimes(inner, times));
  });
}

export function MarkdownHeading({ node, children, ...props }: ComponentPropsWithoutRef<"h2"> & ExtraProps) {
  const { mark, jump } = useContext(HeadingToolsContext);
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
