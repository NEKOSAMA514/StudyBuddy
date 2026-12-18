import { taskStatusLabels } from "../shared/taskStatus";
import type { LibraryFile } from "../types";

export function displayTitle(file: Pick<LibraryFile, "filename" | "note_title">) {
  return file.note_title?.trim() || file.filename;
}

export function inProgress(file: LibraryFile) {
  const status = file.latest_task?.status || (file.kind === "document" ? file.extraction?.status : "");
  return !!status && ["queued", "running", "stopping"].includes(status);
}

export function fileStatusLabel(file: LibraryFile) {
  const status = file.latest_task?.status;
  if (status === "succeeded") return "笔记已生成";
  if (status) return taskStatusLabels[status];
  if (file.kind === "document" && file.extraction && !file.extracted) {
    const labels = { queued: "排队中", running: "正在提取", failed: "提取失败", interrupted: "等待恢复", done: "已提取" };
    return labels[file.extraction.status];
  }
  if (file.kind === "document") return file.extracted === false ? "待处理" : "已提取";
  return "未生成笔记";
}
