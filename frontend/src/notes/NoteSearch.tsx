import { displayTitle } from "../files/fileStatus";
import { noteCenterLink, noteLocationLink } from "../navigation";
import { Fragment, useEffect, useRef, useState } from "react";
import { FileCover } from "../files/FileCover";
import type { LibraryFile } from "../types";
import { Icon } from "../Icon";
import { setNoteMark } from "./NoteMarks";
import { api } from "../api";

type Hit = {
  kind: "video" | "document"; file_id: string; filename: string; filename_highlights: number[][]; task_id: string;
  note_title: string; area: "overview" | "chapter"; chapter_id: string | null;
  title: string; title_highlights: number[][]; snippet: string; snippet_highlights: number[][];
};
type SearchResult = { items: Hit[]; total: number; page: number; page_size: number };

// 按后端返回的字符区间插入高亮节点，原始文本继续作为文本渲染。
function Highlight({ text, ranges }: { text: string; ranges: number[][] }) {
  let cursor = 0;
  const parts = ranges.map(([start, end]) => {
    const before = text.slice(cursor, start);
    cursor = end;
    return <Fragment key={start}>{before}<mark>{text.slice(start, end)}</mark></Fragment>;
  });
  return <>{parts}{text.slice(cursor)}</>;
}

// 章节标题优先，摘要次之，文件和版本弱化；复用已有面板、控件与主题。
export function NoteSearch({ files, query, page, view = "search" }: {
  files: LibraryFile[]; query: string; page: number; view?: "search" | "marks";
}) {
  return <section className={view === "marks" ? "note-search marks" : "note-search search-results"} aria-label="笔记中心">
    <div className="shelf-heading">
      <h1>{view === "marks" ? "我的重点" : "搜索结果"}</h1>
      {view === "marks" && <a className="search-return" href={noteCenterLink({ query, page: 1, view: "search" })}>
        <Icon name="search" /> 搜索笔记
      </a>}
    </div>
    {view === "marks" ? <MarkedNotes key={page} page={page} query={query} files={files} /> : <SearchResults query={query} page={page} />}
  </section>;
}

// 按查询和页码取消旧搜索，并将命中按资料分组后构造精确定位链接。
function SearchResults({ query, page }: { query: string; page: number }) {
  const [attempt, setAttempt] = useState(0);
  const [response, setResponse] = useState<{ key: string; result?: SearchResult; error?: string } | null>(null);
  const key = JSON.stringify([query, page, attempt]);
  useEffect(() => {
    if (!query.trim()) return;
    const controller = new AbortController();
    api<SearchResult>(`/notes/search?${new URLSearchParams({ q: query, page: String(page) })}`, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setResponse({ key, result }); })
      .catch(error => { if (!controller.signal.aborted) setResponse({ key, error: error instanceof Error ? error.message : "搜索失败，请重试。" }); });
    return () => controller.abort();
  }, [query, page, key]);
  const current = response?.key === key ? response : null;
  const result = current?.result;
  const groups = new Map<string, Hit[]>();
  result?.items.forEach(hit => {
    const id = `${hit.kind}/${hit.file_id}`;
    groups.set(id, [...(groups.get(id) || []), hit]);
  });
  function search(nextPage: number) {
    location.hash = noteCenterLink({ query, page: nextPage, view: "search" });
  }
  return <>
    <p className="muted">搜索文件名和最新完成的笔记。多个关键词用空格分隔。</p>
    {!query.trim() ? <p role="status" className="note-search-state">输入关键词，查找视频和文档笔记中的相关内容。</p>
      : !current ? <p role="status" className="note-search-state">正在搜索…</p>
      : current.error ? <div role="status" className="note-search-state"><p>{current.error}</p>
        <button className="secondary" onClick={() => setAttempt(value => value + 1)}>重新搜索</button></div>
      : result && <>
        <p role="status">{result.total ? `找到 ${result.total} 处相关内容` : "没有找到相关内容，试试更短的关键词。"}</p>
        {[...groups].map(([id, hits]) => <section className="note-search-group" key={id}>
          <header className="note-search-source"><Icon name={hits[0].kind === "video" ? "video" : "file-text"} />
            <h2 title={hits[0].filename}>{hits[0].filename_highlights.length
              ? <Highlight text={hits[0].filename} ranges={hits[0].filename_highlights} />
              : displayTitle(hits[0])}</h2></header>
          {hits.map(hit => {
            return <article className="note-search-hit" key={`${hit.task_id}/${hit.chapter_id || "overview"}`}>
              <span className="muted">{hit.area === "overview" ? "文件名、标题与概览" : "章节"}</span>
              <h3><a href={noteLocationLink(hit.file_id, { taskId: hit.task_id, chapterId: hit.chapter_id || undefined, returnTo: { query, page, view: "search" } })}>
                <Highlight text={hit.title} ranges={hit.title_highlights} /></a></h3>
              <p><Highlight text={hit.snippet} ranges={hit.snippet_highlights} /></p>
            </article>;
          })}
        </section>)}
        {result.total > result.page_size && <nav className="note-search-pagination" aria-label="搜索结果分页">
          <button className="secondary" disabled={page <= 1} onClick={() => search(page - 1)}>上一页</button>
          <span>第 {page} / {Math.ceil(result.total / result.page_size)} 页</span>
          <button className="secondary" disabled={page * result.page_size >= result.total} onClick={() => search(page + 1)}>下一页</button>
        </nav>}
      </>}
  </>;
}

type MarkedItem = {
  kind: "video" | "document"; file_id: string; filename: string; task_id: string; note_title: string;
  version: number; chapter_id: string; chapter_title: string; heading_index: number; title: string; snippet: string;
};
type MarkedResult = { items: MarkedItem[]; total: number; page: number; page_size: number };

// 读取当前页仍有效的版本重点，并保留返回重点列表的位置。
function MarkedNotes({ page, query, files }: { page: number; query: string; files: LibraryFile[] }) {
  const [attempt, setAttempt] = useState(0);
  const [kind, setKind] = useState<"all" | "video" | "document">("all");
  const [removing, setRemoving] = useState("");
  const [removeError, setRemoveError] = useState("");
  const write = useRef<AbortController | null>(null);
  useEffect(() => () => write.current?.abort(), []);
  const key = JSON.stringify([page, attempt]);
  const [response, setResponse] = useState<{ key: string; result?: MarkedResult; error?: string } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api<MarkedResult>(`/note-marks?page=${page}`, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setResponse({ key, result }); })
      .catch(error => { if (!controller.signal.aborted) setResponse({ key, error: error instanceof Error ? error.message : "重点读取失败。" }); });
    return () => controller.abort();
  }, [page, key]);
  const current = response?.key === key ? response : null;
  const result = current?.result;
  const groups = new Map<string, MarkedItem[]>();
  result?.items.forEach(item => {
    if (kind !== "all" && item.kind !== kind) return;
    const id = `${item.kind}/${item.file_id}`;
    groups.set(id, [...(groups.get(id) || []), item]);
  });
  function openPage(next: number) {
    location.hash = noteCenterLink({ query, page: next, view: "marks" });
  }
  // 服务只支持按页读取；多页时明确标示筛选范围，不预取其余页。
  async function remove(item: MarkedItem, id: string) {
    if (write.current || !result) return;
    const controller = new AbortController();
    write.current = controller;
    setRemoving(id);
    setRemoveError("");
    try {
      const value = await setNoteMark(`${item.kind}/${item.task_id}`, item.chapter_id, item.heading_index, false, controller.signal);
      if (controller.signal.aborted) return;
      if (value.marked) throw new Error("重点未取消，请重试。");
      if (page > 1 && result.items.length === 1) openPage(page - 1);
      else setAttempt(value => value + 1);
    } catch (error) {
      if (!controller.signal.aborted) setRemoveError(error instanceof Error ? error.message : "取消重点失败，请重试。");
    } finally {
      if (!controller.signal.aborted) { write.current = null; setRemoving(""); }
    }
  }
  return <>
    {!current ? <p role="status" className="note-search-state">正在读取重点…</p>
      : current.error ? <div role="status" className="note-search-state"><p>{current.error}</p>
        <button className="secondary" onClick={() => setAttempt(value => value + 1)}>重新读取重点</button></div>
      : result && <>
        <div className="note-center-status shelf-meta">
          <div role="group" aria-label="筛选本页重点" className="shelf-filters">
            {([["all", "全部"], ["video", "视频"], ["document", "文档"]] as const).map(([type, label]) =>
              <button type="button" key={type} aria-pressed={type === kind} onClick={() => setKind(type)}>
                {result.total > result.page_size && "本页"}{label}
              </button>)}
          </div>
          <p role="status">{result.total ? `已标记 ${result.total} 处重点` : "还没有重点。在笔记章节或简洁小标题旁点击“标为重点”，就会出现在这里。"}</p>
          <button className="mark-action" disabled={!!removing} aria-label="刷新重点" title="刷新重点" onClick={() => {
            setRemoveError(""); setAttempt(value => value + 1);
          }}><Icon name="restart" /></button>
        </div>
        {removeError && <p role="alert" className="notice">{removeError}</p>}
        {!!result.total && !groups.size && <p className="note-search-state">本页没有匹配的重点。</p>}
        {[...groups].map(([id, items]) => <section className="note-search-group" key={id} aria-label={items[0].filename}>
          {items.map(item => {
            const target = JSON.stringify([item.kind, item.task_id, item.chapter_id, item.heading_index]);
            const file = files.find(f => f.id === item.file_id && (f.kind || "video") === item.kind)
              || { id: item.file_id, filename: item.filename, kind: item.kind };
            return <article className="note-search-hit" key={target}>
              <FileCover file={file} noteTitle={item.note_title} />
              <span className="muted" title={item.filename}>{displayTitle(item)}{item.version === 2 && " · 上一份笔记"}
                {item.heading_index > 0 && ` · ${item.chapter_title}`}</span>
              <h3><a href={noteLocationLink(item.file_id, { taskId: item.task_id, chapterId: item.chapter_id, headingIndex: item.heading_index, returnTo: { query, page, view: "marks" } })}>{item.title}</a></h3>
              {item.snippet && <p>{item.snippet}</p>}
              <button className="mark-action" aria-label={`取消重点：${item.title}`} title="取消重点"
                disabled={!!removing} onClick={() => void remove(item, target)}>
                {removing === target ? "…" : <Icon name="star" />}
              </button>
            </article>;
          })}
        </section>)}
        {result.total > result.page_size && <nav className="note-search-pagination" aria-label="重点列表分页">
          <button className="secondary" disabled={page <= 1} onClick={() => openPage(page - 1)}>上一页</button>
          <span>第 {page} / {Math.ceil(result.total / result.page_size)} 页</span>
          <button className="secondary" disabled={page * result.page_size >= result.total} onClick={() => openPage(page + 1)}>下一页</button>
        </nav>}
      </>}
  </>;
}
