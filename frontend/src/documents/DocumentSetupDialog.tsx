import { useEffect, useState } from "react";
import { api } from "../api";
import type { DocumentAnalysisPreview, DocumentFile, NoteStyle } from "../types";
import { GenerationModel, SetupEstimate } from "../settings/GenerationModel";
import { GenerationSetupDialog } from "../settings/GenerationSetupDialog";
import { GenerationSource } from "../settings/GenerationSource";
import { loadGenerationSettings, type APIProfileSummary } from "../settings/generationSettings";
import { NoteStyleCards } from "../settings/NoteStyleCards";

// 已提取文档只预检本次模型和风格，不重复解析或识别。
export function DocumentSetupDialog({ file, regenerating, busy, onStart, onClose, onError }: {
  file: DocumentFile; regenerating: boolean; busy: boolean;
  onStart: (profileId: string, noteStyle: NoteStyle) => Promise<boolean>;
  onClose: () => void; onError: (error: unknown) => void;
}) {
  const [profiles, setProfiles] = useState<APIProfileSummary[] | null>(null);
  const [selected, setSelected] = useState("");
  const [style, setStyle] = useState<NoteStyle>("detailed");
  const [result, setResult] = useState<{ key: string; value: DocumentAnalysisPreview | null } | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  const key = JSON.stringify([file.id, selected, style, attempt]);
  useEffect(() => {
    if (profiles) return;
    const controller = new AbortController();
    setFailed(false);
    loadGenerationSettings(controller.signal, "caller").then(data => {
      if (!controller.signal.aborted) { setProfiles(data.profiles); setSelected(data.active_id); setStyle(data.style); }
    }).catch(error => { if (!controller.signal.aborted) { setFailed(true); onError(error); } });
    return () => controller.abort();
  }, [profiles, attempt, onError]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ llm_profile_id: selected, note_style: style });
    api<DocumentAnalysisPreview>(`/documents/${file.id}/analysis-preview?${params}`, { errorPolicy: "caller", signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setResult({ key, value }); })
      .catch(error => { if (!controller.signal.aborted) { setResult({ key, value: null }); onError(error); } });
    return () => controller.abort();
  }, [file.id, selected, style, key, onError]);
  const preview = result?.key === key ? result.value : undefined;
  const hasToken = profiles?.find(profile => profile.id === selected)?.has_token;
  const settings = () => { onClose(); location.hash = "settings"; };
  const tryAgain = <button type="button" className="text-button" onClick={() => retry(n => n + 1)}>重试</button>;

  return <GenerationSetupDialog title={regenerating ? "重新生成笔记" : "生成笔记"} busy={busy}
    canSubmit={!!preview?.eligible && !!hasToken} onSettings={settings} onClose={onClose}
    onSubmit={async () => { if (await onStart(selected, style)) onClose(); }}>
    <GenerationSource file={file} characters={preview?.character_count ?? file.character_count} />
    {!profiles ? <p role="status">{failed ? <>读取配置失败。{tryAgain}</> : "正在读取生成配置…"}</p> : <>
      <section className="generation-section"><NoteStyleCards value={style} disabled={busy} onChange={next => {
        setResult(null); setStyle(next);
      }} /></section>
      <GenerationModel profiles={profiles} selected={selected} disabled={busy} onSettings={settings}
        onChange={id => { setResult(null); setSelected(id); }}>
        {preview ? <>
          <SetupEstimate characters={preview.character_count} segments={preview.estimated_segments}>
            沿用已有提取内容，不再次 OCR。最多 {preview.limits.characters.toLocaleString()} 字符。
          </SetupEstimate>
          {!preview.eligible && <p className="notice" role="status">{preview.reason}</p>}
        </> : <p role="status">{preview === null ? <>材料预检失败。{tryAgain}</> : "正在检查所选配置的材料规模…"}</p>}
      </GenerationModel>
    </>}
  </GenerationSetupDialog>;
}
