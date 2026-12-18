import { Icon } from "../Icon";
import type { RecognitionCatalog } from "../types";
import { SetupInfo } from "./SetupInfo";

export function RecognitionField({ catalog, kind, value, disabled, onChange, languageMismatch = false }: {
  catalog: RecognitionCatalog; kind: "asr" | "ocr"; value: string; disabled: boolean;
  onChange: (id: string) => void; languageMismatch?: boolean;
}) {
  const label = kind === "asr" ? "语音识别模型" : "OCR 模型";
  const model = catalog.models.find(item => item.id === value);
  const warning = catalog.active_download === value ? "模型正在下载，请稍后重试。"
    : !model?.ready ? "模型文件未准备好，请到模型设置中下载。"
    : !model.runtime_ready ? "运行组件不可用，请在模型设置中检查。"
    : languageMismatch ? "所选语音模型不支持此语言，请更换模型或语言。" : "";
  return <div className="recognition-field" data-kind={kind}>
    <div className="recognition-row">
      <span><Icon name={kind === "asr" ? "voice" : "scan"} />{label}</span>
      <select aria-label={label} value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
        {catalog.models.filter(item => item.kind === kind).map(item =>
          <option key={item.id} value={item.id}>{item.name}{!item.ready ? " · 未下载" : !item.runtime_ready ? " · 引擎未安装" : ""}</option>)}
      </select>
    </div>
    {model?.description && <SetupInfo key={value} label={label + "说明"}>{model.description}</SetupInfo>}
    {warning && <p className="notice" role="status">{warning}</p>}
  </div>;
}
