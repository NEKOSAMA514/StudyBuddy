import { useRef } from "react";
import type { NoteStyle } from "../types";

const defaultInputLimit = 25000;
const outputStages = [
  ["outline", "章节规划"], ["extract", "信息提取"], ["chapters", "正文生成（详尽／简洁）"],
  ["overview", "整体概览"], ["issue_quotes", "存疑引文修正"], ["mind_map", "思维导图"], ["connection_test", "连接测试"],
] as const;

export type GenerationBudgetDraft = {
  input_text_limit: number | "";
  video_body_input_text_limit: number | null;
  output_tokens?: Record<typeof outputStages[number][0], number | "">;
};

export function GenerationBudgetSettings({ noteStyle, budgets, busy, onChange }: {
  noteStyle: NoteStyle;
  budgets: GenerationBudgetDraft;
  busy: boolean;
  onChange: (value: Partial<GenerationBudgetDraft>) => void;
}) {
  const detailed = noteStyle === "detailed";
  const outputTokens = budgets.output_tokens;
  return <details className="api-advanced" onInvalid={event => { event.currentTarget.open = true; }}>
    <summary>高级生成设置</summary>
    <div className="prompt-heading">
      <label htmlFor="note-input-limit">{detailed ? "大纲规划预算（字符）" : "生成输入预算（字符）"}</label>
      <button type="button" className="text-button" disabled={busy} aria-label={detailed ? "恢复大纲规划预算默认值" : "恢复生成输入预算默认值"}
        onClick={() => onChange({ input_text_limit: defaultInputLimit })}>恢复默认</button>
    </div>
    <input id="note-input-limit" type="number" required min={1} step={1} value={budgets.input_text_limit} disabled={busy}
      aria-describedby="note-input-help" onChange={e => onChange({ input_text_limit: e.target.value === "" ? "" : Number(e.target.value) })} />
    <small id="note-input-help" className="settings-help">{detailed
      ? "提高预算可让单次大纲规划覆盖更多材料、减少分段，也会加大单次请求的负载。"
      : "控制简洁笔记每次生成可读入的材料量。提高预算可减少分段。"} 两种风格及所有 API 配置共用此上限，默认 25,000 字符，含提示词和上下文。</small>
    {detailed && <VideoBodyBudget value={budgets.video_body_input_text_limit} busy={busy}
      onChange={video_body_input_text_limit => onChange({ video_body_input_text_limit })} />}
    {outputTokens ? <fieldset className="generation-output-budget" disabled={busy}><legend>各阶段输出上限（Token）</legend>
      {outputStages.map(([key, label]) => <label key={key}>{label}输出上限<input type="number" required min={1} step={1}
        value={outputTokens[key]} onChange={e => onChange({ output_tokens: {
          ...outputTokens, [key]: e.target.value === "" ? "" : Number(e.target.value),
        } })} /></label>)}
      <small>请按模型支持范围填写单次请求的最大输出量。笔记继续或重试时沿用原任务参数。每次生成或重试思维导图都使用最新保存的上限。</small>
    </fieldset> : <p className="settings-help">请重启 StudyBuddy 后端，再重新打开「笔记风格」以设置各阶段输出上限。</p>}
  </details>;
}

// 无效输入仅留在详尽风格的控件内，切换风格后仍保留最近一次合法草稿。
function VideoBodyBudget({ value, busy, onChange }: {
  value: number | null;
  busy: boolean;
  onChange: (value: number | null) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return <>
    <div className="prompt-heading">
      <label htmlFor="note-body-limit">正文合批预算（字符）</label>
      <button type="button" className="text-button" disabled={busy} aria-label="恢复正文合批预算默认值"
        onClick={() => {
          if (input.current) input.current.value = "";
          onChange(null);
        }}>恢复默认</button>
    </div>
    <input ref={input} id="note-body-limit" type="number" min={1} step={1} defaultValue={value ?? ""} disabled={busy}
      placeholder="沿用大纲规划预算" aria-describedby="note-body-help"
      onChange={({ currentTarget }) => {
        if (currentTarget.validity.valid) onChange(currentTarget.value === "" ? null : currentTarget.valueAsNumber);
      }} />
    <small id="note-body-help" className="settings-help">控制详尽视频笔记一次合写多少章节材料，影响生成效率和行文一致性。所有 API 配置共用。留空沿用大纲规划预算，填写后取两者中的较小值。</small>
  </>;
}
