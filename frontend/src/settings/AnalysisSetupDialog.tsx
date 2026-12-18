import { GenerationSource, type SetupSource } from "./GenerationSource";
import { notifyError } from "../notifications";
import { APIProfileSelect } from "./APIProfileSelect";
import { loadGenerationSettings, type APIProfileSummary } from "./generationSettings";
import { GenerationSetupDialog } from "./GenerationSetupDialog";
import { useEffect, useState } from "react";
import type { RecognitionCatalog, AnalysisSelection } from "../types";
import type { VideoAnalysisPreview } from "../types";
import { NoteStyleSelect } from "./NoteStyleSelect";
import { apiUrl, ReportedError, isAbortError, reportClientError, requestJSON } from "../api";


// 创建视频任务前确认本次识别与 API 配置，预检结果绑定当前选择。
export function AnalysisSetupDialog({
  videoId,
  source,
  regenerating = false,
  busy,
  onStart,
  onClose,
  onSettings,
}: {
  videoId?: string;
  source: SetupSource;
  regenerating?: boolean;
  busy: boolean;
  onStart: (selection: AnalysisSelection) => Promise<void>;
  onClose: () => void;
  onSettings: () => void;
}) {
  const [catalog, setCatalog] = useState<RecognitionCatalog | null>(null);
  const [selection, setSelection] = useState<AnalysisSelection | null>(null);
  const [profiles, setProfiles] = useState<APIProfileSummary[]>([]);
  const [failed, setFailed] = useState(false);
  const [preview, setPreview] = useState<{ key: string; value: VideoAnalysisPreview | null } | null>(null);
  const previewKey = JSON.stringify([videoId, selection]);
  const ocrEnabled = selection?.ocr_enabled !== false;
  const ready = selection && catalog && [selection.asr_option, ...(ocrEnabled ? [selection.ocr_option] : [])].every(id => {
    const model = catalog.models.find(item => item.id === id);
    return model?.ready && model.runtime_ready && catalog.active_download !== id;
  });

  useEffect(() => {
    if (!videoId || !selection || !ready) return;
    const controller = new AbortController();
    const { ocr_enabled, ...fields } = selection;
    const params = new URLSearchParams(fields);
    if (ocr_enabled === false) params.set("ocr_enabled", "false");
    requestJSON<VideoAnalysisPreview>(apiUrl(`/videos/${videoId}/analysis-preview?${params}`), { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setPreview({ key: previewKey, value }); })
      .catch(error => {
        if (!controller.signal.aborted && !isAbortError(error)) setPreview({ key: previewKey, value: null });
      });
    return () => controller.abort();
  }, [previewKey, !!ready]);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      requestJSON<RecognitionCatalog>(apiUrl("/settings/recognition"), { signal: controller.signal }),
      loadGenerationSettings(controller.signal),
    ])
      .then(([recognition, llm]) => {
        if (controller.signal.aborted) return;
        setCatalog(recognition);
        setSelection({ asr_option: recognition.settings.asr_option, ocr_option: recognition.settings.ocr_option,
          llm_profile_id: llm.active_id, note_style: llm.style });
        setProfiles(llm.profiles);
      })
      .catch((error) => {
        if (controller.signal.aborted || isAbortError(error)) return;
        setFailed(true);
        if (!(error instanceof ReportedError)) throw error;
      });
    return () => controller.abort();
  }, []);

  async function start() {
    if (!selection) return;
    try {
      await onStart(selection);
    } catch (error) {
      if (isAbortError(error)) return;
      if (!(error instanceof ReportedError)) {
        notifyError(await reportClientError(error, (error as Error).message));
      }
    }
  }

  const unsupportedLanguage =
    selection &&
    selection.asr_option === "paraformer" && catalog?.settings.language === "en";
  const selectedProfile = profiles.find(profile => profile.id === selection?.llm_profile_id);

  function modelSelect(kind: "asr" | "ocr") {
    if (!selection || !catalog) return null;
    const field = kind === "asr" ? "asr_option" : "ocr_option";
    const model = catalog.models.find(
      (item) => item.id === selection[field],
    );
    return (
      <label>
        {kind === "asr" ? "语音识别模型" : "OCR 模型"}
        <select
          aria-label={kind === "asr" ? "语音识别模型" : "OCR 模型"}
          value={selection[field]}
          disabled={busy}
          onChange={(event) =>
            setSelection({
              ...selection,
              [field]: event.target.value,
            })
          }
        >
          {catalog.models
            .filter((item) => item.kind === kind)
            .map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
                {!item.ready
                  ? " · 未下载"
                  : !item.runtime_ready
                    ? " · 引擎未安装"
                    : ""}
              </option>
            ))}
        </select>
        <small>{model?.description}</small>
      </label>
    );
  }

  return (
    <GenerationSetupDialog title={regenerating ? "重新生成笔记" : "生成笔记"}
      busy={busy} canSubmit={!!ready && !unsupportedLanguage && !!selectedProfile?.has_token}
      onSubmit={() => void start()} onClose={onClose} onSettings={onSettings}>
      <GenerationSource file={source} characters={ready && preview?.key === previewKey ? preview.value?.character_count : null} />
      {selection && catalog ? <>
        <section className="generation-section settings-card">
          <NoteStyleSelect value={selection.note_style} disabled={busy}
            onChange={note_style => setSelection({ ...selection, note_style })} />
        </section>
        <section className="generation-section settings-card" aria-label="内容识别">
          <h2>内容识别</h2>
          {modelSelect("asr")}
          <label className="setting-check">
            <input type="checkbox" checked={ocrEnabled} disabled={busy}
              aria-label="识别画面文字（OCR）"
              onChange={event => setSelection({ ...selection, ocr_enabled: event.target.checked ? undefined : false })} />
            <span><strong>识别画面文字（OCR）</strong>
              <small>提取视频中的课件、板书及屏幕文字，辅助生成笔记。</small>
            </span>
          </label>
          {ocrEnabled && modelSelect("ocr")}
          {(!ready || unsupportedLanguage) && <p className="notice">
            {!ready ? "所选识别模型尚未就绪，请先在模型设置中下载或准备文件。"
              : "所选语音模型不支持此语言，请更换模型或语言。"}
          </p>}
        </section>
        <section className="generation-section settings-card" aria-label="生成模型">
          <h2>生成模型</h2>
          <APIProfileSelect profiles={profiles} value={selection.llm_profile_id} disabled={busy}
            onChange={llm_profile_id => setSelection({ ...selection, llm_profile_id })} />
          <div className="video-analysis-preview" role="status">
            {!videoId || !ready ? null
              : preview?.key !== previewKey ? <p>正在检查已有识别材料…</p>
              : !preview.value ? <p>暂无法读取材料规模，仍可生成笔记。</p>
              : preview.value.character_count === null ? <p>{preview.value.reason}</p>
              : <><p>{preview.value.character_count.toLocaleString()} 字符 · {preview.value.estimated_segments === null
                ? "暂无法估算片段" : `预计 ${preview.value.estimated_segments} 段`}</p>
                {preview.value.reason && <p className="muted">{preview.value.reason}</p>}
                <p className="muted">按已有识别文字估算，实际以本次识别结果为准；片段数不是费用或耗时估价。</p></>}
          </div>
          {!selectedProfile?.has_token && <p className="notice">
            所选 API 配置不可用或尚未保存密钥，请先到模型设置填写。
          </p>}
        </section>
      </> : !failed && <p role="status">正在读取模型…</p>}
    </GenerationSetupDialog>
  );
}
