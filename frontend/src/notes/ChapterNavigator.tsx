import { useContext, useEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import type { NoteTimeLocation } from "../types";
import { clock, noteTimeRanges } from "../util/time";
import { PanelResize, ReaderContext } from "./ReaderTools";
import type { ReadingTools } from "./NotesPanel";

type NavigableChapter = NoteTimeLocation & { chapter_id: string; title: string; source_label?: string };
type Entry = { section: HTMLElement; marked: boolean; headings: { node: HTMLElement; label: string; marked: boolean }[] };
const tabs = ["文件列表", "章节目录", "生成管理"] as const;

// KaTeX 同时渲染视觉层和无障碍层，侧栏公式只保留一份原文。
function headingLabel(node: HTMLElement) {
  if (!node.querySelector(".katex")) return node.textContent || "";
  const copy = node.cloneNode(true) as HTMLElement;
  for (const formula of copy.querySelectorAll(".katex")) {
    formula.replaceWith(formula.querySelector("annotation")?.textContent || formula.textContent || "");
  }
  return copy.textContent || "";
}

// 使用已经渲染的 Markdown 标题，避免对公式、代码块和链接再做一次文本解析。
export function ChapterNavigator({ chapters, notesRef, anchorPrefix = "note-block", reader }: {
  reader?: ReadingTools;
  chapters: NavigableChapter[];
  notesRef: RefObject<HTMLElement | null>;
  anchorPrefix?: string;
}) {
  const { rail, toolbar, closeSidebar } = useContext(ReaderContext);
  const [tab, setTab] = useState<typeof tabs[number]>("章节目录");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [active, setActive] = useState(0);
  const [sub, setSub] = useState<HTMLElement | null>(null);
  const progress = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLElement>(null);

  useEffect(() => {
    const root = notesRef.current;
    if (!root) return;
    let items: Entry[] = [];
    let frame = 0;
    const measure = () => {
      frame = 0;
      const bounds = root.getBoundingClientRect();
      const top = (toolbar?.closest("header")?.getBoundingClientRect().bottom || 0) + 32;
      const distance = bounds.height - window.innerHeight + top;
      if (progress.current) {
        const ratio = distance > 0 ? Math.min(1, Math.max(0, (top - bounds.top) / distance)) : 1;
        progress.current.style.transform = "scaleX(" + ratio + ")";
      }
      // 下一章进入视口上方四分之一时切换，避免短章刚露头就抢走高亮。
      const readingLine = Math.max(top, window.innerHeight * .25);
      let index = 0;
      if (bounds.bottom <= window.innerHeight + 2 && bounds.top < 0) index = items.length - 1;
      else while (items[index + 1]?.section.getBoundingClientRect().top <= readingLine) index++;
      setActive(index);
      const headings = items[index]?.headings || [];
      let current = null;
      for (const { node } of headings) {
        if (node.getBoundingClientRect().top > readingLine) break;
        current = node;
      }
      setSub(current);
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure); };
    const marked = '.note-mark-button[aria-pressed="true"]';
    const collect = () => {
      items = Array.from(root.querySelectorAll<HTMLElement>(".summary-section"), section => ({
        section, marked: !!section.querySelector(marked),
        headings: Array.from(section.querySelectorAll<HTMLElement>(".note-markdown :is(h2,h3,h4,h5,h6):not(.sr-only)"),
          node => ({ node, label: headingLabel(node), marked: !!node.closest(".note-heading")?.querySelector(marked) })),
      }));
      setEntries(items);
      schedule();
    };
    collect();
    const observer = new MutationObserver(collect);
    observer.observe(root, { childList: true, subtree: true, attributeFilter: ["aria-pressed"] });
    const resize = new ResizeObserver(schedule);
    resize.observe(root);
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      observer.disconnect();
      resize.disconnect();
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      cancelAnimationFrame(frame);
    };
  }, [notesRef, toolbar]);

  useEffect(() => {
    const nav = scroller.current;
    const current = nav?.querySelector<HTMLElement>(".current-subheading") || nav?.querySelector<HTMLElement>("[aria-current]");
    if (!nav || !current || nav.matches(":hover, :focus-within")) return;
    const rect = current.getBoundingClientRect();
    const box = nav.getBoundingClientRect();
    if (rect.top < box.top || rect.bottom > box.bottom) nav.scrollTop += rect.top - box.top - box.height / 3;
  }, [active, sub, tab]);

  function go(node?: HTMLElement) {
    if (!node) return;
    closeSidebar();
    node.tabIndex = -1;
    node.focus({ preventScroll: true });
    node.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }
  if (!rail) return null;
  const generationLabel = reader?.failed ? "生成失败" : reader?.percent != null ? `生成中 ${reader.percent}%` : "生成管理";
  return <>
    {toolbar && createPortal(<div className="reader-progress" ref={progress} />, toolbar)}
    {createPortal(<>
      <PanelResize side="left" />
      <div className="reader-tabs" role="group" aria-label="侧栏内容">
        {tabs.map(label => (reader || label !== "生成管理") && <button key={label} aria-pressed={tab === label}
          data-failed={label === "生成管理" && reader?.failed || undefined}
          onClick={() => setTab(label)}>{label === "生成管理" ? generationLabel : label}</button>)}
      </div>
      {tab === "生成管理" && reader ? reader.generation : tab !== "文件列表" && <nav ref={scroller} className="chapter-navigator" aria-label="笔记章节导航">
        {!chapters.length && <p>这份笔记暂无章节目录。</p>}
        {chapters.map((chapter, index) => {
          const entry = entries[index];
          const location = chapter.source_label || noteTimeRanges(chapter).map(r => clock(r.start_seconds) + "–" + clock(r.end_seconds)).join("、");
          return <div key={chapter.chapter_id}>
            <button className="chapter-mark" data-chapter={chapter.chapter_id} aria-current={index === active ? "location" : undefined}
              aria-label={"跳转到第 " + (index + 1) + " 章：" + chapter.title}
              aria-controls={anchorPrefix + "-" + chapter.chapter_id} onClick={() => go(entry?.section)}>
              <span>{String(index + 1).padStart(2, "0")}</span>
              <span>{chapter.title}{location && <small title={location}>{location}</small>}</span>
              {entry?.marked && <span className="chapter-star" aria-hidden="true">★</span>}
            </button>
            {entry?.headings.map(({ node, marked, label }, i) => index === active &&
              <button key={i} className={"chapter-subheading" + (node === sub ? " current-subheading" : "")}
                onClick={() => go(node)}>{label}{marked && <span className="chapter-star">★</span>}</button>)}
          </div>;
        })}
      </nav>}
    </>, rail)}
  </>;
}
