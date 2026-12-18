import type { APIProfileSummary } from "./generationSettings";
import { SetupInfo } from "./SetupInfo";
import type { ReactNode } from "react";

export function GenerationModel({ profiles, selected, disabled, onChange, onSettings, children, extractOnly }: {
  profiles: APIProfileSummary[]; selected: string; disabled: boolean; onChange: (id: string) => void;
  onSettings: () => void; children?: ReactNode; extractOnly?: boolean;
}) {
  const current = profiles.find(profile => profile.id === selected);
  return <section aria-label="生成模型" className="generation-section settings-card generation-model">
    <h2>生成模型</h2>
    <select aria-label="API 配置" value={selected} disabled={disabled} onChange={event => onChange(event.target.value)}>
      {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name}</option>)}
    </select>
    {current?.model && <small className="model-id">{current.model}</small>}
    {!current?.has_token && <p className="notice">尚未配置 API 密钥。{extractOnly && "本次仍可仅提取文档。"}
      <button type="button" className="text-button" onClick={onSettings} disabled={disabled}>前往模型设置</button></p>}
    {children}
  </section>;
}

export function SetupEstimate({ characters, segments, children }: {
  characters: number; segments: number | null; children: ReactNode;
}) {
  return <div className="setup-estimate">
    <span>{characters.toLocaleString()} 字符{segments === null ? "" : ` · 预计 ${segments} 段`}</span>
    <SetupInfo label="材料预估说明">{children}</SetupInfo>
  </div>;
}
