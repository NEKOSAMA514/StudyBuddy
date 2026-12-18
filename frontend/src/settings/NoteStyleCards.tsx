import { useId } from "react";
import { Icon } from "../Icon";
import type { NoteStyle } from "../types";

export function NoteStyleCards({ value, disabled, onChange }: {
  value: NoteStyle; disabled: boolean; onChange: (style: NoteStyle) => void;
}) {
  const name = useId();
  return <fieldset className="generation-styles" disabled={disabled}>
    <legend>笔记风格</legend>
    <div>{([
      ["concise", "简洁笔记", "快速了解主要内容", "file-text"],
      ["detailed", "详尽笔记", "保留原理、过程与细节", "book"],
    ] as const).map(([style, title, hint, icon]) => <label key={style}>
      <input type="radio" name={name} value={style} aria-label={title} checked={value === style} onChange={() => onChange(style)} />
      <Icon name={icon} /><span><strong>{title}</strong><small>{hint}</small></span>
      <span className="selection-mark" aria-hidden="true">{value === style ? "✓" : ""}</span>
    </label>)}</div>
  </fieldset>;
}
