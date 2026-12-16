import { notifySuccess } from "../notifications";
import { useSettingsForm } from "./useSettingsForm";
import type { NoteStyle } from "../types";
import { GenerationBudgetSettings, type GenerationBudgetDraft } from "./GenerationBudgetSettings";

type Config = GenerationBudgetDraft & { summary_prompt: string; note_style: NoteStyle };

// 默认风格、补充要求和生成预算通过同一表单保存。
export function NoteStyleSettings({ onSaved, onClose }: { onSaved: () => void; onClose: () => void }) {
  const { draft: config, setDraft: setConfig, busy, save, reading } = useSettingsForm<Config>("/settings/note-style", () => {
    onSaved();
    notifySuccess("笔记风格保存成功。");
  });
  if (!config) return reading.error ? <div className="settings-read-error" role="status"><span>{reading.error}</span><button type="button" className="secondary" onClick={reading.retry}>重新读取设置</button></div> : <p>正在读取设置…</p>;
  return <form className="settings-card note-defaults" onSubmit={(event) => { event.preventDefault(); void save(); }}>
    <fieldset className="style-options" aria-label="默认笔记风格" disabled={busy}>
      <legend>笔记风格</legend>
      {([["detailed", "详尽", "保留讲解与例子"], ["concise", "简洁", "只看章节要点"]] as const).map(([style, label, description]) =>
        <label key={style}>
          <strong>{label}</strong>
          <input type="radio" name="note-style" value={style} aria-label={label} aria-describedby={`describe-${style}`}
            checked={config.note_style === style} onChange={() => setConfig({ ...config, note_style: style })} />
          <small id={`describe-${style}`}>{description}</small>
        </label>)}
    </fieldset>
    <div className="prompt-heading">
      <label htmlFor="summary-prompt">笔记补充要求（选填）</label>
      <button type="button" className="text-button" disabled={busy}
        onClick={() => setConfig({ ...config, summary_prompt: "" })}>清空补充要求</button>
    </div>
    <textarea id="summary-prompt" maxLength={10000} rows={3} disabled={busy} aria-describedby="summary-prompt-help"
      placeholder="例如：用一个例子解释关键步骤。"
      value={config.summary_prompt} onChange={(event) => setConfig({ ...config, summary_prompt: event.target.value })} />
    <small className="settings-help" id="summary-prompt-help">留空使用默认规则。补充要求可调整笔记的组织和讲解方式。</small>
    <GenerationBudgetSettings noteStyle={config.note_style} budgets={config} busy={busy}
      onChange={budgets => setConfig({ ...config, ...budgets })} />
    <small className="settings-help" id="note-style-save-help">笔记风格和补充要求在下次生成笔记时生效。调整思维导图上限后，可直接重试导图。</small>
    <div className="settings-actions">
      <button className="text-button" type="button" onClick={onClose}>取消</button>
      <button className="primary" type="submit" disabled={busy} aria-describedby="note-style-save-help">{busy ? "正在保存…" : "保存笔记风格"}</button>
    </div>
  </form>;
}
