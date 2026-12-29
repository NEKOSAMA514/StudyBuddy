import { forgetDownloadedTask } from "../downloads/useVideoDownload";
import type { SetupSource } from "../settings/GenerationSource";
import type { AnalysisSelection } from "../types";
import { useEffect, useRef, useState } from "react";
import { api, ReportedError, writeResultUnknown } from "../api";
import type { TaskReceipt, Video } from "../types";
import {
  AnalysisSetupDialog,
} from "../settings/AnalysisSetupDialog";
import { createAnalysis } from "./requests";

type IntakeSource = { kind: "upload"; file: Video } | { kind: "download"; file: SetupSource };

// 两种视频共用确认和回执；仅链接下载需要先导入成品。
export function useDownloadAnalysis({
  blocked,
  refresh,
  onOpen,
  onError,
  onBusyChange,
  navigationKey,
}: {
  blocked: boolean;
  refresh: () => Promise<unknown>;
  onOpen: (video: Video, receipt: TaskReceipt, source: IntakeSource["kind"]) => void;
  onError: (error: unknown) => void;
  onBusyChange: (busy: boolean) => void;
  navigationKey: string;
}) {
  const [source, setSource] = useState<IntakeSource | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const lifetime = useRef(new AbortController());
  useEffect(() => {
    lifetime.current = new AbortController();
    setSource(null);
    setBusy(false);
    return () => { lifetime.current.abort(); onBusyChange(false); };
  }, [navigationKey, onBusyChange]);
  // 导入与建任务均同步防重，列表刷新失败也不丢弃已经接受的任务回执。
  async function start(selection: AnalysisSelection) {
    if (!source || blocked || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    onBusyChange(true);
    onError("");
    const signal = lifetime.current.signal;
    try {
      const video = source.kind === "upload" ? source.file : await api<Video>(`/video-downloads/${source.file.id}/import`, {
        method: "POST", errorPolicy: "caller", signal,
      });
      if (source.kind === "download") void refresh().catch(error => { if (!signal.aborted) onError(error); });
      const receipt = await createAnalysis(video.id, selection, signal);
      if (signal.aborted) return;
      if (typeof receipt?.task_id !== "string" || !receipt.task_id.trim()) throw new ReportedError("未收到任务编号。");
      setSource(null);
      if (source.kind === "download") forgetDownloadedTask(source.file.id);
      onOpen(video, receipt, source.kind);
      void refresh().catch(onError);
    } catch (error) {
      if (!signal.aborted) {
        if (writeResultUnknown(error)) {
          onError(new ReportedError(`暂时无法确认提交结果，请先查看最新任务；不会自动重新提交。\n${error.message}`));
          void refresh().catch(() => {});
        } else onError(error);
      }
    } finally {
      inFlight.current = false;
      if (!signal.aborted) { setBusy(false); onBusyChange(false); }
    }
  }
  return {
    busy,
    openDownload: (file: SetupSource) => setSource({ kind: "download", file }),
    openUpload: (file: Video) => setSource({ kind: "upload", file }),
    dialog: source && (
      <AnalysisSetupDialog
        source={source.file}
        regenerating={source.kind === "upload" && !!source.file.latest_task}
        videoId={source.kind === "upload" ? source.file.id : undefined}
        busy={busy || blocked}
        onStart={start}
        onClose={() => setSource(null)}
        onSettings={() => {
          setSource(null);
          location.hash = "settings";
        }}
      />
    ),
  };
}
