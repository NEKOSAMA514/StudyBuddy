import { VideoTaskActions, VideoTaskCard, VideoTaskPreview } from "./files/VideoTaskCard";
import { formatSize } from "./util/formatSize";
import { useEffect, useId, useState } from "react";
import { FileCover } from "./files/FileCover";
import { videoDuration } from "./util/time";
import type { SetupSource } from "./settings/GenerationSource";
import { Icon } from "./Icon";
import { notifyError } from "./notifications";
import { errorText, reportClientError } from "./api";
import { BilibiliLogin } from "./BilibiliLogin";
import { useVideoDownload, type QualityOption } from "./downloads/useVideoDownload";

const stages: Record<string, string> = { parsing: "正在解析", downloading: "正在下载", merging: "正在合并", checking: "正在校验", failed: "下载失败", interrupted: "下载已中断" };

function fileSize(option?: QualityOption) {
  const bytes = option?.filesize;
  if (bytes == null) return "大小未知";
  return (option?.approximate ? "约 " : "") + formatSize(bytes);
}

function qualityLabel(height: number, options?: QualityOption[]) {
  const option = options?.find(item => item.height === height);
  return `${height}P · ${option?.ext?.toUpperCase() || "格式未知"} · ${fileSize(option)}`;
}

// 展示链接、分 P、画质和下载状态，业务流程统一由下载 Hook 管理。
export function VideoDownload({ onGenerateNotes, disabled }: {
  onGenerateNotes: (source: SetupSource) => void;
  disabled: boolean;
}) {
  const menuId = useId();
  const [copied, setCopied] = useState<{ path: string } | null>(null);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(null), 1800);
    return () => window.clearTimeout(timer);
  }, [copied]);
  const { input, download, login } = useVideoDownload();
  const { parsing, url, metadata, quality, selectedPart, metadataReady, pendingPart, displayedDuration, busy, bilibiliLink,
    parseError, retryParse, canRestore, restorePart, parse, selectPart, selectQuality, changeUrl, bilibiliMode } = input;
  const { task, running, localPath, openingFolder, pollingError, start, openFolder, clearResult, retry: retryDownload } = download;
  const { session: bilibiliSession, intent: loginIntent, continueAnonymously, open: openLogin, close: closeLogin, complete: completeLogin } = login;

  const showMode = bilibiliLink && (bilibiliMode === "anonymous" || bilibiliSession?.state === "logged_in");
  const showLogin = bilibiliLink && (bilibiliSession?.state === "logged_out" || bilibiliSession?.state === "expired");
  const title = pendingPart ? `P${pendingPart.page} ${pendingPart.title}` : metadata?.title;

  const completed = task?.status === "succeeded";
  const source = metadata?.source?.platform;
  const platform = source?.toLowerCase() === "bilibili" || bilibiliLink ? "B 站" : source?.toLowerCase() === "youtube" ? "YouTube" : source;
  const duration = videoDuration(displayedDuration);
  const finalOption = task ? task.metadata?.quality_options?.find(option => option.height === task.quality) : undefined;

  const coverFormat = (task ? finalOption : metadata?.quality_options?.find(option => option.height === quality))?.ext;

  return <><section className="panel video-download" aria-label="视频链接下载">
    <label htmlFor="video-link" className="intake-copy"><strong>下载视频</strong>
      <span>粘贴视频网址、分享文案或 <span className="bv-label">BV 号</span></span>
      <img className="entry-art" alt="" src="/download.svg" />
    </label>
    <form className="video-link-form" onSubmit={event => { event.preventDefault(); void parse(); }}>
      <div className="video-link-controls">
        <div className="video-link-field"><Icon name="link" />
        <input id="video-link" aria-label="视频链接" type="text" required autoComplete="off" placeholder="视频链接或 BV 号" value={url} disabled={(busy && metadataReady) || running}
          onChange={event => changeUrl(event.target.value)} /></div>
        <button type="submit" className="primary" disabled={busy || running || !url.trim()}>{parsing ? "正在解析…" : "解析链接"}</button>
      </div>
    </form>
    {!showMode && !showLogin && <small>B 站、YouTube 等</small>}
    {showMode && <div className="bilibili-parse-mode">
      {bilibiliMode === "anonymous" ? <span role="status">匿名模式</span>
        : <span className="bilibili-online">B 站已登录</span>}
      <span aria-hidden="true">·</span><button type="button" className="secondary" disabled={busy || running}
        onClick={() => void parse(bilibiliMode === "anonymous" ? "auto" : "anonymous")}>
        {bilibiliMode === "anonymous" ? "使用登录账号解析" : "使用匿名解析"}
      </button>
    </div>}
    {showLogin && !showMode && <div className="bilibili-session" role="status">
      <span>{bilibiliSession?.state === "expired" ? "登录已过期" : "B 站未登录"}</span>
      <button type="button" disabled={busy || running} onClick={openLogin}>{bilibiliSession?.state === "expired" ? "重新登录" : "扫码登录"}</button>
    </div>}
    {loginIntent && <BilibiliLogin immediate={loginIntent.immediate} canContinue={!!loginIntent.url}
      session={bilibiliSession} onClose={closeLogin} onContinue={continueAnonymously}
      onSuccess={completeLogin} />}
  </section>
  {(parseError || metadata || task || pollingError) && <VideoTaskCard label="视频下载结果" locked={busy || (running && !pollingError)} onDismiss={clearResult}>
    {parseError && <div className="video-parse-error"><span role="status">{parseError}</span>
      <button type="button" className="secondary" onClick={() => void retryParse()}>重新解析</button>
      {canRestore && <button type="button" className="secondary" onClick={restorePart}>返回上一个分 P</button>}
    </div>}
    {metadata && <>
      <VideoTaskPreview title={title} hint={completed ? qualityLabel(task.quality, task.metadata?.quality_options) : undefined}
        meta={[platform, duration, task ? `${task.quality}P · ${fileSize(finalOption)}` : null].filter(Boolean).join(" · ")}
        cover={<FileCover compactVideo imageAlt="视频封面" file={{ id: metadata.url, filename: "视频", media_info: { thumbnail: metadata.thumbnail, container: coverFormat } }} />} />
      {!task && !pollingError && <div className="download-options">
        {metadata.parts && metadata.parts.length > 1 && <div className="video-quality-controls">
          <label htmlFor="video-part">视频分 P</label>
          <select id="video-part" value={selectedPart} disabled={running || (busy && metadataReady)} onChange={event => selectPart(Number(event.target.value))}>
            {metadata.parts.map(part => <option key={part.page} value={part.page}>P{part.page} · {part.title} · {videoDuration(part.duration)}</option>)}
          </select>
        </div>}
        {busy && !metadataReady && <p role="status">{pendingPart ? `正在读取 P${pendingPart.page}…` : "正在读取视频信息…"}</p>}
        <div className="video-quality-controls">
          <select id="video-quality" aria-label="下载画质" value={quality} disabled={busy || running || !metadataReady} onChange={event => selectQuality(Number(event.target.value))}>
            {quality === "" && <option value="" disabled>请选择画质</option>}
            {metadata.qualities.map(height => <option key={height} value={height}>{qualityLabel(height, metadata.quality_options)}</option>)}
          </select>
          <button type="button" className="primary" disabled={busy || running || !metadataReady || quality === ""} onClick={() => void start()}>下载视频</button>
        </div>
        {metadata.default_quality === null && <p>请选择画质。</p>}
      </div>}
    </>}
    {task && !completed && !pollingError && <div className="video-download-status" role="status">
      <strong>{stages[task.stage] || "下载处理中"}</strong>
      {running && <>
        <progress aria-label="下载进度" max={100} value={task.progress ?? undefined} />
        {task.progress !== null && <small>{task.progress.toFixed(1)}%</small>}
      </>}
      {!running && <button type="button" className="secondary" disabled={busy} onClick={() => void start()}>重新下载</button>}
      {task.error && <small>{errorText(task.error, "下载未完成，可重新下载。")}</small>}
    </div>}
    {completed && <VideoTaskActions status="downloaded" disabled={disabled || busy} generate={() => onGenerateNotes({ id: task.id, filename: task.path?.split(/[\\/]/).pop() || task.metadata?.title || "下载的视频",
          note_title: task.metadata?.title, duration: task.metadata?.duration, media_info: { thumbnail: task.metadata?.thumbnail, source: task.metadata?.source } })}>
      {copied && copied.path === localPath && <span className="copy-feedback" role="status">已复制</span>}
      <button type="button" className="file-menu-trigger download-more" aria-label="更多下载操作" popoverTarget={menuId}>···</button>
      <div id={menuId} className="file-action-menu download-menu" role="group" aria-label="下载操作" popover="auto"
        onClick={event => { if ((event.target as HTMLElement).closest("button")) event.currentTarget.hidePopover(); }}>
        <button type="button" disabled={openingFolder} onClick={() => void openFolder()}>{openingFolder ? "正在打开…" : "打开文件所在位置"}</button>
        <button type="button" disabled={!localPath} onClick={() => void Promise.resolve().then(() => navigator.clipboard.writeText(localPath!)).then(() => setCopied({ path: localPath! })).catch(error => void reportClientError(error, "下载路径复制失败，请重试。").then(notifyError))}>复制下载路径</button>
        <button type="button" disabled={busy || !metadataReady} onClick={() => void start()}>重新下载</button>
      </div>
    </VideoTaskActions>}
    {pollingError && (
      <div className="video-download-retry"><span role="status">下载状态读取失败。</span>
        <button
          type="button"
          className="secondary"
          onClick={retryDownload}
        >
          重新读取状态
        </button>
      </div>
    )}
  </VideoTaskCard>}</>;
}
