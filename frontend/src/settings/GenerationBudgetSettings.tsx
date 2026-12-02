import type { NoteStyle } from "../types";
import { APIProfileSelect } from "./APIProfileSelect";
import { defaultInputLimit, useAPISettings } from "./useAPISettings";

export function GenerationBudgetSettings({ noteStyle, onSaved }: { noteStyle: NoteStyle; onSaved: () => void }) {
  const { saved, editing, update, select, busy, failed, message, saveBudgets } = useAPISettings(onSaved);
  if (!saved || !editing) return <p role="status">{failed ? "无法读取生成预算，请重新打开笔记风格后重试。" : "正在读取生成预算…"}</p>;
  const detailed = noteStyle === "detailed";
  return <form className="settings-card" onSubmit={event => { event.preventDefault(); void saveBudgets(detailed); }}>
    <APIProfileSelect profiles={saved.profiles} value={editing.id} disabled={busy}
      onChange={id => select(saved.profiles.find(p => p.id === id)!)} />
    <div className="prompt-heading">
      <label htmlFor="note-input-limit">{detailed ? "大纲规划预算（字符）" : "生成输入预算（字符）"}</label>
      <button type="button" className="text-button" disabled={busy} aria-label={detailed ? "恢复大纲规划预算默认值" : "恢复生成输入预算默认值"}
        onClick={() => update({ input_text_limit: defaultInputLimit })}>恢复默认</button>
    </div>
    <input id="note-input-limit" type="number" required min={1} step={1} value={editing.input_text_limit} disabled={busy}
      aria-describedby="note-input-help" onChange={e => update({ input_text_limit: e.target.value === "" ? "" : Number(e.target.value) })} />
    <small id="note-input-help" className="settings-help">{detailed
      ? "提高预算可让单次大纲规划覆盖更多材料、减少分段，也会加大单次请求的负载。"
      : "控制简洁笔记每次生成可读入的材料量。提高预算可减少分段。"} 两种模式共用此上限，默认 25,000 字符，含提示词和上下文。</small>
    {detailed && <>
      <div className="prompt-heading">
        <label htmlFor="note-body-limit">正文合批预算（字符）</label>
        <button type="button" className="text-button" disabled={busy} aria-label="恢复正文合批预算默认值"
          onClick={() => update({ video_body_input_text_limit: null })}>恢复默认</button>
      </div>
      <input id="note-body-limit" type="number" min={1} step={1} value={editing.video_body_input_text_limit ?? ""} disabled={busy}
        placeholder="沿用大纲规划预算" aria-describedby="note-body-help"
        onChange={e => update({ video_body_input_text_limit: e.target.value === "" ? null : Number(e.target.value) })} />
      <small id="note-body-help" className="settings-help">控制详尽视频笔记一次合写多少章节材料，影响生成效率和行文一致性。留空沿用大纲规划预算，填写后取两者中的较小值。</small>
    </>}
    {message && <p role="status">{message}</p>}
    <div className="settings-actions">
      <button type="submit" className="secondary" disabled={busy}>{busy ? "正在保存…" : "保存本组预算"}</button>
    </div>
  </form>;
}
