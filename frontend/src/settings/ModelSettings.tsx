import { useEffect, useRef, useState } from "react";
import { Icon } from "../Icon";
import { RecognitionSettings } from "./RecognitionSettings";
import { NetworkSettings } from "./NetworkSettings";
import { NoteStyleSettings } from "./NoteStyleSettings";
import { APISettings } from "./APISettings";
import { MinerUSettings } from "./MinerUSettings";
import { CredentialSettings } from "./CredentialSettings";

const categories = [
  ["style", "笔记风格", "book"], ["llm", "API设置", "key"], ["asr", "语音识别模型", "voice"],
  ["ocr", "OCR 模型", "expand"], ["network", "网络代理", "globe"], ["credentials", "登录凭证管理", "user"],
] as const;
type Category = typeof categories[number][0];

// 保持 API 设置为原有首次入口。切换类别时重置滚动位置并清理上一类的请求。
export function ModelSettings({ onSaved, onClose }: { onSaved: (close: boolean) => void; onClose: () => void }) {
  const [category, setCategory] = useState<Category>("llm");
  return <section className="model-settings">
    <h1 id="settings-title">设置</h1>
    <div className="model-category-tabs" role="tablist" aria-label="设置类别" aria-orientation="vertical">
      {categories.map(([id, label, icon], index) => (
        <button type="button" role="tab" id={`model-tab-${id}`} aria-controls="model-category-panel"
          aria-selected={category === id} tabIndex={category === id ? 0 : -1} key={id} onClick={() => setCategory(id)}
          onKeyDown={event => {
            const count = categories.length;
            const next = ({ Home: 0, End: count - 1, ArrowUp: (index + count - 1) % count, ArrowLeft: (index + count - 1) % count,
              ArrowDown: (index + 1) % count, ArrowRight: (index + 1) % count } as Record<string, number>)[event.key];
            if (next === undefined) return;
            event.preventDefault();
            const tab = categories[next][0];
            document.getElementById(`model-tab-${tab}`)?.focus();
            setCategory(tab);
          }}>
          <Icon name={icon} />{label}
        </button>
      ))}
    </div>
    <div key={category} id="model-category-panel" role="tabpanel" aria-labelledby={`model-tab-${category}`}>
      {category === "credentials" ? <CredentialSettings /> : category === "network" ? <NetworkSettings /> : category === "style" ? <NoteStyleSettings onClose={onClose} onSaved={() => onSaved(false)} /> : category === "llm" ? <><APISettings onSaved={onSaved} /><MinerUSettings onSaved={() => onSaved(false)} /></> : <RecognitionSettings kind={category} onSaved={() => onSaved(false)} />}
    </div>
  </section>;
}

// 管理设置覆盖层的打开和关闭，底下的资料详情继续保留。
export function ModelSettingsDialog({
  onSaved,
  onClose,
}: {
  onSaved: (close: boolean) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="settings-dialog app-settings-dialog"
      aria-labelledby="settings-title"
      onCancel={onClose}
      onClick={(event) => {
        if (event.target === dialog.current) {
          const bounds = dialog.current!.getBoundingClientRect();
          if (
            event.clientX < bounds.left ||
            event.clientX > bounds.right ||
            event.clientY < bounds.top ||
            event.clientY > bounds.bottom
          )
            onClose();
        }
      }}
    >
      <button
        className="dialog-close"
        type="button"
        aria-label="关闭设置"
        onClick={onClose}
      >
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15" /></svg>
      </button>
      <ModelSettings onSaved={onSaved} onClose={onClose} />
    </dialog>
  );
}
