import { lazy, Suspense, useRef } from "react";
import { DocumentSourceLabel } from "./DocumentSourceLabel";
import { EmptyNotes, NotesPanel, type ReadingTools } from "../notes/NotesPanel";
import type { ReadState } from "../notes/useNoteResult";
import { apiUrl } from "../api";
import type { DocumentNotesResult, DocumentTask } from "../types";
import { ChapterNavigator } from "../notes/ChapterNavigator";
import { NoteMarkButton, useNoteMarks } from "../notes/NoteMarks";
import { NoteMindMap, useNoteMindMap } from "../notes/NoteMindMap";

const Markdown = lazy(() => import("../notes/NoteMarkdown"));

// 展示文档章节及来源位置，阅读和版本失败入口复用共用笔记面板。
export function DocumentNotes({ reader, result, reading, versionReading, task, versions, select, returnToGeneration, jump }: {
  reader?: ReadingTools; reading: ReadState; versionReading: ReadState;
  result: DocumentNotesResult | null; task: DocumentTask | null; versions: DocumentTask[];
  select: (id: string) => void; returnToGeneration: () => void;
  jump: (id: string) => void;
}) {
  const root = useRef<HTMLElement>(null);
  const chapters = result?.chapters || [];
  const concise = result?.note_style === "concise";
  const marks = useNoteMarks("document", task?.id, !!result?.complete && task?.status === "succeeded");
  const hasOverview = !concise && !!(result?.overview_paragraphs.length || task?.config.outline_preview);
  const mindMap = useNoteMindMap("document", result?.complete && task?.status === "succeeded" ? task.id : undefined);
  const noteTitle = task?.status === "succeeded" && result?.complete !== false ? result?.title.trim() : undefined;
  const mindMapView = <NoteMindMap map={mindMap} title={result?.title || ""} />;
  return <NotesPanel reader={reader} noteTitle={noteTitle} id="document-notes" title="文档笔记" notesRef={root} style={result?.note_style}
    navigation={chapters.length > 0 || reader?.generation ? <ChapterNavigator
        noteTitle={noteTitle}
        mapAction={mindMap.unavailable ? undefined : mindMap.actions[0]} chapters={chapters.map(c => ({ ...c, source_label: c.source_labels.join("；") }))}
      notesRef={root} anchorPrefix="document-note" /> : undefined}
    downloads={result && task ? { txt: apiUrl(`/document-analyses/${task.id}/notes?format=txt`),
      md: apiUrl(`/document-analyses/${task.id}/notes?format=md`) } : undefined}
    actions={mindMap.actions}
    versions={{ ...versionReading, visible: true, selectedId: task?.id, latestId: versions[0]?.id,
      previousId: versions[1]?.id, select, returnToGeneration }} reading={reading}>
    {result?.complete === false && <p className="notes-partial" role="status">未完成笔记 · 已完成 {result.completed_segments}/{result.total_segments} 段 · 覆盖至 {result.covered_until_unit} 的第 {result.covered_until_offset} 字符</p>}
    {hasOverview && <div className="overview">
      <span className="eyebrow">材料导览</span>
      {result?.overview_paragraphs.length ? <><h3>{result.title}</h3>{result.overview_paragraphs.map((p, i) => <p key={i}>{p}</p>)}
        <ul className="summary-tags">{result.tags.map((tag, i) => <li key={i}>#{tag}</li>)}</ul></> : <p>{task?.config.outline_preview}</p>}
      {mindMapView}
    </div>}
    {!result && !reader?.generation && !reading.loading && !reading.error && <EmptyNotes />}
    {concise && <h3 className="note-title">{result.title}</h3>}
    {!hasOverview && mindMapView}
    {marks.notice}
    <div className="timeline">{chapters.map((chapter, index) => <article className="summary-section" id={`document-note-${chapter.chapter_id}`} tabIndex={-1} key={chapter.chapter_id}>
      <div className="chapter-meta">
        {!concise && <span className="chapter-number">第 {index + 1} 章</span>}
        <DocumentSourceLabel labels={chapter.source_labels} />
        {!concise && <NoteMarkButton state={marks} chapter={chapter.chapter_id} />}
        {!!chapter.source_ids?.length && <button className="document-source-jump text-button" onClick={() => jump(chapter.source_ids[0])}>查看原文</button>}
      </div>
      {(!concise || result.total_segments > 1) && <div className="note-heading"><h3>{chapter.title}</h3></div>}
      <Suspense fallback={<p className="note-markdown-loading" role="status">正在显示正文…</p>}><Markdown
        onSourceJump={concise ? id => { if (chapter.source_ids.includes(id)) jump(id); } : undefined}
        headingAction={concise && marks.enabled ? index => <NoteMarkButton state={marks} chapter={chapter.chapter_id} heading={index} /> : undefined}
        visuals={chapter.visuals}
      >{chapter.markdown}</Markdown></Suspense>
    </article>)}</div>
    {!!result?.source_issues.length && <details className="note-source-issues"><summary>存疑部分</summary>
      {result.source_issues.map((issue, i) => <div key={i}>{issue.quote && <p>原文：{issue.quote}</p>}<p>{issue.reason}</p></div>)}
    </details>}
  </NotesPanel>;
}
