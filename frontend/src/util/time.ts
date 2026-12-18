import type { NoteTimeLocation, NoteTimeRange } from "../types";

// 将秒数格式化为时分秒，供播放器、依据和任务显示复用。
export function clock(seconds: number) {
  const total = Math.max(0, Math.floor(seconds));
  return `${Math.floor(total / 60)
    .toString()
    .padStart(2, "0")}:${(total % 60).toString().padStart(2, "0")}`;
}

// 工作台的视频时长超过一小时后使用 HH:MM:SS；播放器时间戳沿用原约定。
export function videoDuration(seconds: number | null | undefined) {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return "时长未知";
  const hours = Math.floor(seconds / 3600);
  return hours ? `${String(hours).padStart(2, "0")}:${clock(seconds % 3600)}` : clock(seconds);
}

export function noteTimeRanges({ start_seconds, end_seconds, timestamp_basis, time_ranges }: NoteTimeLocation): NoteTimeRange[] {
  if (time_ranges) return time_ranges.map(range => ({ timestamp_basis, ...range }));
  return typeof start_seconds === "number" && Number.isFinite(start_seconds) &&
    typeof end_seconds === "number" && Number.isFinite(end_seconds)
    ? [{ start_seconds, end_seconds, timestamp_basis }]
    : [];
}
