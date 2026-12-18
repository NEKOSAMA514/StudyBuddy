import type { SetupSource } from "./settings/GenerationSource";
import { Icon } from "./Icon";
import { notifyError } from "./notifications";
import { errorText, reportClientError } from "./api";
import { BilibiliLogin } from "./BilibiliLogin";
import { useVideoDownload, type QualityOption } from "./downloads/useVideoDownload";

const stages: Record<string, string> = { completed: "下载完成", failed: "下载失败", interrupted: "下载已中断" };

function qualityLabel(height: number, options?: QualityOption[]) {
  const option = options?.find(item => item.height === height);
  if (!option) return `${height}P · 格式未知 · 大小未知`;
  const bytes = option.filesize;
  const size = bytes === null ? "大小未知" : `${option.approximate ? "约 " : ""}${bytes >= 1024 ** 3 ? (bytes / 1024 ** 3).toFixed(2) + " GB" : bytes >= 1024 ** 2 ? (bytes / 1024 ** 2).toFixed(1) + " MB" : Math.ceil(bytes / 1024) + " KB"}`;
  return `${height}P · ${option.ext?.toUpperCase() || "格式未知"} · ${size}`;
}

// 展示链接、分 P、画质和下载状态，业务流程统一由下载 Hook 管理。
export function VideoDownload({ onGenerateNotes, disabled }: {
  onGenerateNotes: (source: SetupSource) => void;
  disabled: boolean;
}) {
  const { input, download, login } = useVideoDownload();
  const { url, metadata, quality, selectedPart, metadataReady, pendingPart, displayedDuration, busy, bilibiliLink,
    parse, selectPart, selectQuality, changeUrl, bilibiliMode } = input;
  const { task, running, localPath, openingFolder, pollingError, start, openFolder, retry: retryDownload } = download;
  const { session: bilibiliSession, intent: loginIntent, continueAnonymously, open: openLogin, close: closeLogin, complete: completeLogin } = login;

  return <section className="panel video-download" aria-label="视频链接下载">
    <label htmlFor="video-link" className="intake-copy"><strong>下载视频</strong>
      <span>粘贴视频网址、分享文案或 BV 号</span>
      <img className="entry-art" alt="" src="/download.svg" />
    </label>
    <form className="video-link-form" onSubmit={event => { event.preventDefault(); void parse(); }}>
      <div className="video-link-controls">
        <div className="video-link-field"><Icon name="link" />
        <input id="video-link" aria-label="视频链接" type="text" required autoComplete="off" placeholder="视频链接或 BV 号" value={url} disabled={busy || running}
          onChange={event => changeUrl(event.target.value)} /></div>
        <button type="submit" className={metadataReady ? "secondary" : "primary"} disabled={busy || running || !url.trim()}>{busy && !task ? "正在解析…" : "解析链接"}</button>
      </div>
    </form>
    <small>B 站、YouTube 等</small>
    {bilibiliLink && (bilibiliMode === "anonymous" || bilibiliSession?.state === "logged_in") && <div className="bilibili-parse-mode">
      {bilibiliMode === "anonymous" ? <span role="status">本轮使用匿名解析和下载。</span>
        : <span>默认使用已登录的 B 站会话。</span>}
      {bilibiliSession?.state === "logged_in" && <button type="button" className="secondary" disabled={busy || running}
        onClick={() => void parse(bilibiliMode === "anonymous" ? "auto" : "anonymous")}>
        {bilibiliMode === "anonymous" ? "使用登录凭证解析" : "匿名解析"}
      </button>}
    </div>}
    {bilibiliLink && (bilibiliSession?.state === "logged_out" || bilibiliSession?.state === "expired") && <div className="bilibili-session" role="status">
      <span>扫码登录 B 站，可使用登录凭证解析视频和获取平台字幕。</span>
      <button type="button" disabled={busy || running} onClick={openLogin}>扫码登录</button>
    </div>}
    {loginIntent && <BilibiliLogin immediate={loginIntent.immediate} canContinue={!!loginIntent.url}
      session={bilibiliSession} onClose={closeLogin} onContinue={continueAnonymously}
      onSuccess={completeLogin} />}
    {metadata && <div className="video-link-preview">
      {metadata.thumbnail && <img src={metadata.thumbnail} alt="视频封面" referrerPolicy="no-referrer" onError={event => { event.currentTarget.hidden = true; }} />}
      <div><h3>{pendingPart ? `P${pendingPart.page} ${pendingPart.title}` : metadata.title}</h3><p>时长：{displayedDuration == null ? "未知" : `${Math.floor(displayedDuration / 60)}:${String(Math.floor(displayedDuration % 60)).padStart(2, "0")}`}</p>
        {metadata.parts && metadata.parts.length > 1 && <div className="video-quality-controls">
          <label htmlFor="video-part">视频分 P</label>
          <select id="video-part" value={selectedPart} disabled={running || (busy && metadataReady)} onChange={event => selectPart(Number(event.target.value))}>
            {metadata.parts.map(part => <option key={part.page} value={part.page}>P{part.page} · {part.title} · {Math.floor(part.duration / 60)}:{String(Math.floor(part.duration % 60)).padStart(2, "0")}</option>)}
          </select>
        </div>}
        <p> </p>
        {busy && <p role="status">正在读取视频信息…</p>}
        <div className="video-quality-controls"><label htmlFor="video-quality">下载画质</label>
          <select id="video-quality" value={quality} disabled={busy || running || !metadataReady} onChange={event => selectQuality(Number(event.target.value))}>
            {quality === "" && <option value="" disabled>请选择画质</option>}
            {metadata.qualities.map(height => <option key={height} value={height}>{qualityLabel(height, metadata.quality_options)}</option>)}
          </select>
          <button type="button" className="primary" disabled={busy || running || !metadataReady || quality === ""} onClick={() => void start()}>{running ? "下载中…" : "下载视频"}</button>
        </div>
        {metadata.default_quality === null && <p>请选择画质。</p>}
      </div>
    </div>}
    {task && <div className="video-download-status" role="status">
      {!running && <strong>{stages[task.stage] || task.stage}</strong>}
      {running && <>
        <progress aria-label="下载进度" max={100} value={task.progress ?? undefined} />
        {task.progress !== null && <small>{task.progress.toFixed(1)}%</small>}
      </>}
      {task.status === "succeeded" && <div className="video-download-actions">
        <button type="button" className="primary" disabled={disabled} onClick={() => onGenerateNotes({ id: task.id, filename: task.path?.split(/[\\/]/).pop() || task.metadata?.title || "下载的视频",
          note_title: task.metadata?.title, duration: task.metadata?.duration, media_info: { thumbnail: task.metadata?.thumbnail, source: task.metadata?.source } })}>开始生成笔记</button>
        <button type="button" className="secondary" disabled={!localPath} onClick={() => void navigator.clipboard.writeText(localPath!).catch(error => void reportClientError(error, "下载路径复制失败，请重试。").then(notifyError))}>复制下载路径</button>
        <button type="button" className="secondary" disabled={openingFolder} onClick={() => void openFolder()}>{openingFolder ? "正在打开…" : "打开文件所在位置"}</button>
      </div>}
      {task.error && <small>{errorText(task.error, "下载未完成，可重新下载。")}</small>}
    </div>}
    {pollingError && (
      <div className="video-download-retry">
        <button
          type="button"
          className="secondary"
          onClick={retryDownload}
        >
          重新读取下载状态
        </button>
      </div>
    )}  </section>;
}
