import { Fragment, lazy, Suspense, useRef } from "react";
import type { Result, Task, Evidence, NoteChapter, NoteTimeRange } from "../types";
import { EmptyNotes, NotesPanel, type ReadingTools } from "../notes/NotesPanel";
import type { ReadState } from "../notes/useNoteResult";
import { notesUrl } from "../api";
import { clock, noteTimeRanges } from "../util/time";
import { EvidenceTable } from "./EvidenceTable";
import { ReaderAside } from "../notes/ReaderTools";
import { ChapterNavigator } from "../notes/ChapterNavigator";
import { NoteMarkButton, useNoteMarks } from "../notes/NoteMarks";
import { NoteMindMap, useNoteMindMap } from "../notes/NoteMindMap";

const NoteMarkdown = lazy(() => import("../notes/NoteMarkdown"));

function TimeRangeButtons({ ranges, onJump }: { ranges: NoteTimeRange[]; onJump: (seconds: number) => void }) {
  return <div className="note-time-ranges">
    {ranges.map(({ start_seconds, end_seconds, timestamp_basis }) => (
      <button type="button" className="time-button" key={`${start_seconds}-${end_seconds}`}
        onClick={() => onJump(start_seconds)}>
        {clock(start_seconds)}–{clock(end_seconds)}
        {timestamp_basis === "frame" && <span className="timestamp-basis"> 画面采样</span>}
      </button>
    ))}
  </div>;
}

// 展示视频导览、分段正文与章级依据，复用版本控件和按需 Markdown 渲染。
export function Notes({
  reader, citationId, onCitation,
  result,
  reading,
  versionReading,
  evidenceReading,
  task,
  hasVersions,
  onVersionChange,
  latestVersionId,
  previousVersionId,
  onReturnToGeneration,
  processing,
  availableEvidence,
  jump,
}: {
  reader?: ReadingTools;
  citationId: string | null;
  onCitation: (id: string | null) => void;
  result: Result | null;
  reading: ReadState; versionReading: ReadState; evidenceReading: ReadState;
  task: Task | null;
  hasVersions: boolean;
  onVersionChange: (id: string) => void;
  latestVersionId?: string;
  previousVersionId?: string;
  onReturnToGeneration: () => void;
  processing: boolean;
  availableEvidence: Evidence[];
  jump: (seconds: number, noteId?: string) => void;
}) {
  const notesRef = useRef<HTMLElement>(null);
  const issues = result?.source_issues || [];
  const headings = result?.chapters || [];
  const concise = result?.note_style === "concise";
  const marks = useNoteMarks("video", task?.id, !!result && task?.status === "succeeded" && result.complete !== false);
  const guides = new Map(result?.segment_guides?.map((guide) => [guide.first_chapter_id, guide]));
  const finalOverview = result?.overview_paragraphs.length ? result : null;
  const preview = task?.config?.outline_preview;
  const overview = concise ? [] : finalOverview?.overview_paragraphs || (preview ? [preview] : []);
  const mindMap = useNoteMindMap("video", result && task?.status === "succeeded" && result.complete !== false ? task.id : undefined);
  const noteTitle = task?.status === "succeeded" && result?.complete !== false ? result?.title.trim() : undefined;
  const mindMapView = <NoteMindMap map={mindMap} title={result?.title || ""} inlineRegenerate />;
  function citation(block: NoteChapter) {
    const evidenceIds = new Set(block.evidence_ids);
    const open = citationId === block.chapter_id;
    const anchor = `note-block-${block.chapter_id}`;
    const panel = `block-evidence-${block.chapter_id}`;
    return (
      <>
        <button
          className="cite-button"
          title={`${evidenceIds.size} 条原始记录`}
          aria-expanded={open}
          aria-controls={panel}
          onClick={() => onCitation(open ? null : block.chapter_id)}
        >
          {open ? "收起本章依据" : "查看本章依据"}
        </button>
        {open && (
          <ReaderAside title={"本章依据 · " + block.title} onClose={() => onCitation(null)}>
            <div id={panel}>
              {evidenceReading.loading && <p role="status">正在读取依据…</p>}
              {evidenceReading.error && <div className="reader-state" role="status"><span>{evidenceReading.error}</span>
                <button className="secondary" onClick={evidenceReading.retry}>重新读取依据</button></div>}
              <EvidenceTable
                transcriptSource={result?.recognition?.transcript_source || task?.config?.transcript_source}
                items={availableEvidence.filter((item) =>
                  evidenceIds.has(item.id),
                )}
                onJump={(seconds) => jump(seconds, anchor)}
              />
            </div>
          </ReaderAside>
        )}
      </>
    );
  }
  return (
    <NotesPanel reader={reader} noteTitle={noteTitle} id="video-notes" title="视频笔记" notesRef={notesRef} style={result?.note_style}
      navigation={headings.length > 0 || reader?.generation ? <ChapterNavigator
        noteTitle={noteTitle} hideTimeRanges={concise && result?.source_anchor_version === 1}
        mapAction={mindMap.unavailable ? undefined : mindMap.actions[0]} chapters={headings} notesRef={notesRef} /> : undefined}
      downloads={result && task ? { txt: notesUrl(task.id), md: notesUrl(task.id, "md") } : undefined}
      versions={{ ...versionReading, visible: hasVersions, selectedId: task?.id, latestId: latestVersionId,
        previousId: previousVersionId, select: onVersionChange, returnToGeneration: onReturnToGeneration }} reading={reading}>
      {result?.complete === false && (
        <div className="notes-partial" role="status">
          {result.format_version === 5
            ? <strong>可读 {result.published_chapters}/{result.total_chapters} 章 · 已完成 {result.completed_chapters}/{result.total_chapters} 章</strong>
            : <strong>已完成 {result.completed_segments}/{result.total_segments} 段 · {concise ? `原记录已处理至第 ${result.source_cursor?.offset || 0} 字符` : `覆盖 00:00–${clock(result.covered_until_seconds || 0)}`}</strong>}
          <p>{processing ? "后续内容正在生成，已完成内容可先阅读和下载。" : "已完成内容可继续阅读和下载。"}</p>
        </div>
      )}
      {!!overview.length && <div className="overview video-overview">
        <span className="eyebrow">材料导览</span>
        {finalOverview && <h3>{finalOverview.title}</h3>}
        {overview.map((paragraph, index) => (
          <p key={index}>{paragraph}</p>
        ))}
        {finalOverview && !!finalOverview.tags.length && (
          <ul className="summary-tags" aria-label="关键标签">
            {finalOverview.tags.map((tag, index) => (
              <li key={index}>#{tag}</li>
            ))}
          </ul>
        )}
        {mindMapView}
      </div>}
      {marks.notice}
      {result ? (
        <>
          {concise && <h2 className="note-title">{result.title}</h2>}
          {!overview.length && mindMapView}
          {!concise && <div className="section-label">
            按章节梳理 <span>{headings.length} 章</span>
          </div>}
          <div className="timeline">
            {headings.map((heading, index) => {
              const guide = guides.get(heading.chapter_id);
              const anchor = `note-block-${heading.chapter_id}`;
              const ranges = noteTimeRanges(heading);
              const grouped = (result.total_segments || 1) > 1 && heading.title.trim() !== result.title.trim();
              const inlineTimes = concise && result.source_anchor_version === 1;
              return (
                <Fragment key={heading.chapter_id}>
                {guide && (
                  <aside className="overview segment-overview" aria-label={`第${guide.index}段导览`}>
                    <span className="eyebrow">第 {guide.index} 段导览 · {clock(guide.start_seconds)}–{clock(guide.end_seconds)}</span>
                    <p>{guide.summary}</p>
                  </aside>
                )}
                <article
                  className="summary-section"
                  id={anchor}
                  tabIndex={-1}
                >
                  {!inlineTimes && <div className="chapter-meta">
                    {!concise && <span className="chapter-number">第 {index + 1} 章</span>}
                  {ranges.length
                    ? <TimeRangeButtons ranges={ranges} onJump={seconds => jump(seconds, anchor)} />
                    : <span className="timestamp-basis">暂无语音定位</span>}
                    {!concise && <NoteMarkButton state={marks} chapter={heading.chapter_id} />}
                    {!concise && !reader && citation(heading)}
                  </div>}
                  {(!concise || grouped) && <div className="note-heading"><h3>{heading.title}</h3></div>}
                  <div className="note-subsection">
                    <Suspense fallback={<p className="note-markdown-loading" role="status">正在显示正文…</p>}>
                        <NoteMarkdown visuals={heading.visuals} separateHeadingTime={concise && !!reader} headingOffset={concise ? (grouped ? 2 : 1) : 0} onTimeJump={concise ? seconds => jump(seconds, anchor) : undefined}
                          headingAction={concise && marks.enabled ? index => <NoteMarkButton state={marks} chapter={heading.chapter_id} heading={index} /> : undefined}>
                          {heading.markdown}
                        </NoteMarkdown>
                    </Suspense>
                  </div>
                  {!concise && reader && citation(heading)}
                </article>
                </Fragment>
              );
            })}
          </div>
          {!!issues.length && (
            <aside className="note-source-issues" aria-label="存疑部分">
              <details>
                <summary>存疑部分：</summary>
                <ul>
                  {issues.map((issue) => {
                    const anchor = `note-issue-${issue.id}`;
                    const ranges = noteTimeRanges(issue);
                    return <li key={issue.id} id={anchor} tabIndex={-1}>
                      {issue.quote && <p>原文：{issue.quote}</p>}
                      <p>存疑原因：{issue.reason}</p>
                      {issue.time_ranges?.length
                        ? <TimeRangeButtons ranges={ranges} onJump={seconds => jump(seconds, anchor)} />
                        : ranges.map(({ start_seconds, end_seconds }) =>
                          <p key={`${start_seconds}-${end_seconds}`}>{clock(start_seconds)} - {clock(end_seconds)}</p>)}
                    </li>;
                  })}
                </ul>
              </details>
            </aside>
          )}
        </>
      ) : reading.loading || reading.error ? null : preview ? (
        <p className="muted">{processing ? "材料导览已生成，章节正文正在整理。" : "材料导览已保存，章节正文尚未完成，可继续或重试任务。"}</p>
      ) : (
        !reader?.generation && <EmptyNotes processing={processing} />
      )}
    </NotesPanel>
  );
}
