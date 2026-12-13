import type { ComponentProps } from "react";
import { TaskProgress } from "../TaskProgress";
import type { Task, DocumentTask, TaskReceipt } from "../types";
import { taskStatusLabels, terminal } from "../shared/taskStatus";

type Version = Task | DocumentTask;

export function ReaderGeneration({ analysis, progress, detail, versions, onStart, onControl, onDetails, disabled }: {
  analysis: { task: Version | null; busy: boolean; receipt: Pick<TaskReceipt, "task_id"> | null;
    missing: boolean; reconnecting: boolean; retryRead: () => void };
  progress: ComponentProps<typeof TaskProgress>["progress"];
  detail?: string;
  versions: { versions: Version[]; task: Version | null; select: (id: string) => void };
  onStart: () => void;
  onControl: (action: "retry" | "stop" | "resume") => void;
  onDetails: () => void;
  disabled: boolean;
}) {
  const { missing, reconnecting, receipt } = analysis;
  const task = receipt ? null : analysis.task;
  const status = task?.status;
  const label = missing ? "无法同步" : reconnecting ? "重新连接中" : status ? taskStatusLabels[status] : "同步中";
  const busy = disabled || analysis.busy || !!receipt || missing;
  const active = status && !terminal.has(status);
  return <section className="reader-generation" aria-label="生成管理">
    <div className="generation-summary">
      <header>
        <strong>生成进度</strong>
        <span role="status" className={`status-pill ${status || ""}`}>{label}</span>
        <button className="text-button" onClick={onDetails}>查看详情 →</button>
      </header>
      {task && <TaskProgress compact progress={progress} status={status} label="笔记生成" detail={detail} />}
      {missing && <button className="secondary" onClick={analysis.retryRead}>重新读取任务</button>}
      {task?.error?.message && <p role="alert">{task.error.message}</p>}
    </div>
    <div className="generation-actions">
      {active && <button className="secondary" disabled={busy || status === "stopping"}
        onClick={() => onControl("stop")}>{status === "stopping" ? "正在停止…" : "停止处理"}</button>}
      {status === "failed" && <button className="primary" disabled={busy} onClick={() => onControl("retry")}>重试任务</button>}
      {(status === "paused" || status === "interrupted") &&
        <button className="primary" disabled={busy} onClick={() => onControl("resume")}>继续处理</button>}
      {!active && !receipt && <button className={status === "succeeded" ? "primary" : "secondary"}
        disabled={busy} onClick={onStart}>重新生成笔记</button>}
    </div>
    <strong>笔记版本</strong>
    <div className="generation-versions">{versions.versions.map((version, i) => {
      const selected = versions.task?.id === version.id;
      return <button className="generation-version" key={version.id} aria-pressed={selected}
        onClick={() => versions.select(version.id)}>
        {i ? "上一份笔记" : "最新笔记"}{selected && " ✓"}
        <small>{new Date(version.updated_at).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}</small>
      </button>;
    })}</div>
  </section>;
}
