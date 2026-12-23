import { useContext, useEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import type { NoteTimeLocation } from "../types";
import { clock, noteTimeRanges } from "../util/time";
import { FileCover } from "../files/FileCover";
import { Icon } from "../Icon";
import { PanelResize, ReaderContext } from "./ReaderTools";

type NavigableChapter = NoteTimeLocation & { chapter_id: string; title: string; source_label?: string };
type Entry = { section: HTMLElement; marked: boolean; headings: { node: HTMLElement; label: string; marked: boolean }[] };
const tabs = ["章节目录", "重点章节", "文件列表"] as const;

// 只滚动当前显示的导航容器，不打断用户悬停浏览或键盘定位。
function followHeading(nav: HTMLElement | null) {
  if (!nav || !nav.clientHeight || nav.matches(":hover, :focus-within")) return;
  const current = nav.querySelector<HTMLElement>(".current-subheading") || nav.querySelector<HTMLElement>("[aria-current]");
  if (!current) return;
  const rect = current.getBoundingClientRect();
  const box = nav.getBoundingClientRect();
  if (rect.top < box.top || rect.bottom > box.bottom) nav.scrollTop += rect.top - box.top - box.height / 3;
}

function chapterLocation(chapter: NavigableChapter) {
  return chapter.source_label || noteTimeRanges(chapter).map(r => clock(r.start_seconds) + "–" + clock(r.end_seconds)).join("、");
}

// KaTeX 同时渲染视觉层和无障碍层，侧栏公式只保留一份原文。
function headingLabel(node: HTMLElement) {
  if (!node.querySelector(".katex")) return node.textContent || "";
  const copy = node.cloneNode(true) as HTMLElement;
  for (const formula of copy.querySelectorAll(".katex")) {
    formula.replaceWith(formula.querySelector("annotation")?.textContent || formula.textContent || "");
  }
  return copy.textContent || "";
}

// Keep unique titles uncluttered; include their time buttons only to disambiguate duplicates.
function readHeadings(section: HTMLElement, marked: string): Entry["headings"] {
  const headings = Array.from(section.querySelectorAll<HTMLElement>(".note-markdown :is(h2,h3,h4,h5,h6):not(.sr-only)"),
    node => ({ node, label: headingLabel(node).trim(), marked: !!node.closest(".note-heading")?.querySelector(marked) }));
  const counts = new Map<string, number>();
  for (const { label } of headings) counts.set(label, (counts.get(label) || 0) + 1);
  for (const entry of headings) {
    if ((counts.get(entry.label) || 0) < 2) continue;
    const buttons = entry.node.parentElement?.matches(".video-heading-row")
      ? entry.node.parentElement.querySelectorAll(".time-button") : [];
    for (const button of buttons) entry.label += " " + button.textContent?.trim();
  }
  return headings;
}

// 使用已经渲染的 Markdown 标题，避免对公式、代码块和链接再做一次文本解析。
export function ChapterNavigator({ chapters, notesRef, noteTitle, mapAction, anchorPrefix = "note-block", hideTimeRanges = false }: {
  noteTitle?: string;
  chapters: NavigableChapter[];
  notesRef: RefObject<HTMLElement | null>;
  anchorPrefix?: string;
  hideTimeRanges?: boolean;
  mapAction?: { label: string; disabled?: boolean; onSelect: () => void };
}) {
  const { rail, toolbar, closeSidebar, file } = useContext(ReaderContext);
  const [tab, setTab] = useState<typeof tabs[number]>("章节目录");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [active, setActive] = useState(0);
  const [sub, setSub] = useState<HTMLElement | null>(null);
  const progress = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLElement>(null);
  const compact = useRef<HTMLElement>(null);
  const hasChapters = chapters.length > 0;
  const [inChapters, setInChapters] = useState(false);
  const [bookmark, setBookmark] = useState<{ y: number; section?: HTMLElement } | null>(null);

  useEffect(() => {
    const root = notesRef.current;
    if (!root || !hasChapters) return;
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
      setInChapters(!!items.length && items[0].section.getBoundingClientRect().top <= readingLine);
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
        headings: readHeadings(section, marked),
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
  }, [notesRef, toolbar, hasChapters]);

  useEffect(() => {
    followHeading(scroller.current);
    followHeading(compact.current);
  }, [active, sub, tab, entries]);

  useEffect(() => {
    const size = new ResizeObserver(() => {
      followHeading(scroller.current);
      followHeading(compact.current);
    });
    if (scroller.current) size.observe(scroller.current);
    if (compact.current) size.observe(compact.current);
    return () => size.disconnect();
  }, [tab, rail, toolbar]);

  function go(node?: HTMLElement) {
    if (!node) return;
    setBookmark({ y: window.scrollY, section: entries[active]?.section });
    closeSidebar();
    node.tabIndex = -1;
    node.focus({ preventScroll: true });
    node.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }
  if (!rail || !file) return null;
  const { filename } = file;
  const focus = tab === "重点章节";
  const count = entries.filter(entry => entry.marked).length;
  const video = anchorPrefix === "note-block";
  const current = inChapters && chapters[active];
  return <>
    {toolbar && hasChapters && createPortal(<>
      <div className="reader-progress" ref={progress} />
      {current && <span className="reader-position" title={current.title}>第 {active + 1} 章 · {current.title}</span>}
      <nav className="compact-chapters" ref={compact} aria-label="章节速览">
        {chapters.map((chapter, index) => (
          <button key={chapter.chapter_id} type="button" aria-current={index === active ? "location" : undefined}
            title={hideTimeRanges ? chapter.title : chapter.title + " " + chapterLocation(chapter)} aria-label={`第 ${index + 1} 章：${chapter.title}`}
            onClick={() => go(entries[index]?.section)}>
            {String(index + 1).padStart(2, "0")}
            {entries[index]?.marked && <span aria-label="重点" />}
          </button>
        ))}
      </nav>
      {bookmark && <button type="button" className="reader-return" title="回到刚才" aria-label="回到刚才" onClick={() => {
        bookmark.section?.focus({ preventScroll: true });
        window.scrollTo({ top: bookmark.y, behavior: "instant" });
        setBookmark(null);
      }}><Icon name="return" />回到刚才</button>}
    </>, toolbar)}
    {createPortal(<>
      <PanelResize side="left" />
      <div className="reader-cover">
        <FileCover file={file} noteTitle={noteTitle} />
        <div><strong title={filename}>{noteTitle || filename}</strong><small>{video ? "视频" : "文档"}{hasChapters && ` · ${chapters.length} 章`}</small></div>
      </div>
      <div className="reader-tabs" role="group" aria-label="侧栏内容">
        {tabs.map(label => <button key={label} type="button" aria-label={label} title={label}
          aria-pressed={tab === label} onClick={() => setTab(label)}>
          {label === "文件列表" ? <Icon name="folder" /> : label === "章节目录" ? "章节" : "重点 " + count}
        </button>)}
        {mapAction && <button className="reader-map" type="button" aria-label="导图" title={mapAction.label}
          disabled={mapAction.disabled} onClick={() => { closeSidebar(); mapAction.onSelect(); }}>
          <Icon name="network" />导图
        </button>}
      </div>
      {tab !== "文件列表" && <nav ref={scroller} className="chapter-navigator" aria-label="笔记章节导航">
        {!hasChapters && !focus && <p>章节生成后会显示在这里。</p>}
        {focus && !entries.some(entry => entry.marked) && <p>还没有重点，点击正文中的 ☆ 即可标记。</p>}
        {chapters.map((chapter, index) => {
          const entry = entries[index];
          if (focus && !entry?.marked) return null;
          const location = hideTimeRanges ? "" : chapterLocation(chapter);
          return <div key={chapter.chapter_id}>
            <button className="chapter-mark" data-chapter={chapter.chapter_id} aria-current={index === active ? "location" : undefined}
              aria-label={"跳转到第 " + (index + 1) + " 章：" + chapter.title}
              aria-controls={anchorPrefix + "-" + chapter.chapter_id} onClick={() => go(entry?.section)}>
              <span>{String(index + 1).padStart(2, "0")}</span>
              <span>{chapter.title}{entry?.marked && <Icon name="star" />}{location && <small title={location}>{location}</small>}</span>
            </button>
            {entry?.headings.map(({ node, marked, label }, i) => (focus ? marked : index === active) &&
              <button key={i} className={"chapter-subheading" + (node === sub ? " current-subheading" : "")}
                onClick={() => go(node)}>{label}</button>)}
          </div>;
        })}
      </nav>}
    </>, rail)}
  </>;
}
