import { useEffect, useState } from "react";
import { useScopedRead } from "../shared/useScopedRead";

type VersionTask = { id: string; status: string; notes_state: string; updated_at: string };

// 管理两份成功笔记与当前草稿的选择，刷新失败时保留已读版本。
export function useNoteVersions<T extends VersionTask>({ scope, path, current, timestamp, onError, requestedId, navigationKey, initiallyDetails = false, preparing = false }: {
  scope: string; path: string; current: T | null; timestamp: (task: T) => string;
  onError: (error: unknown) => void; requestedId?: string; navigationKey?: string; initiallyDetails?: boolean; preparing?: boolean;
}) {
  type Selection = { scope: string; generation: "details" | "follow" } | { scope: string; generation?: never; task: T };
  const [selected, setSelected] = useState<Selection | null>(null);
  const reading = useScopedRead<T[]>({ identity: scope, path,
    refreshKey: JSON.stringify([current?.id, current?.status, requestedId]),
    errorMessage: "版本列表读取失败。", onError });
  const { confirmed } = reading;
  const versionsBeforeRefresh = reading.data || [];
  let completed = versionsBeforeRefresh;
  if (current?.status === "succeeded" && current.notes_state === "ready") {
    completed = [current, ...completed.filter(item => item.id !== current.id)]
      .sort((a, b) => timestamp(b).localeCompare(timestamp(a)) || b.id.localeCompare(a.id)).slice(0, 2);
  }
  // 只有版本列表本轮读取成功，才合入当前成功任务并确认旧版本已被淘汰。
  const versions = confirmed ? completed : versionsBeforeRefresh;
  const draft = current && current.status !== "succeeded" ? current : null;
  const choices = [...versions, ...(draft ? [draft] : [])];
  if (current && !choices.some(item => item.id === current.id)) choices.push(current);
  const following = draft?.notes_state === "partial" ? draft : completed[0] || current;
  const selectionScope = JSON.stringify([scope, navigationKey || requestedId || ""]);
  const choice = selected?.scope === selectionScope ? selected : null;
  // 生成页跟随轮询到的任务；回执到达时新任务可能还没读到，不能固定当时的旧版本。
  const selection = choice?.generation ? following : choice?.task;
  const chosen = choices.find(item => item.id === selection?.id);
  const requested = requestedId ? versions.find(item => item.id === requestedId) : null;
  const automatic = requestedId ? requested || null : following;
  const task = chosen || (selection && !confirmed ? selection : automatic);
  useEffect(() => {
    if (confirmed && selection && !chosen) setSelected(null);
  }, [confirmed, selection, chosen]);
  // 任务进度跟随当前任务，阅读版本可以独立切换。只有主动点“回到生成”才离开阅读器。
  const generating = preparing || (!!current && current.status !== "succeeded");
  return {
    generating,
    inReader: (choice ? choice.generation !== "details" : !initiallyDetails || current?.status === "succeeded") && (generating || (task?.status === "succeeded" && task.notes_state === "ready")),
    showGeneration: () => setSelected({ scope: selectionScope, generation: "details" }),
    followGeneration: () => setSelected({ scope: selectionScope, generation: "follow" }),
    task, versions, hasVersions: !!choices.length || !!selection,
    requestedUnavailable: !!requestedId && confirmed && !requested && !selection,
    latestId: versions[0]?.id, previousId: versions[1]?.id,
    select: (id: string) => {
      const item = choices.find(value => value.id === id);
      if (item) setSelected({ scope: selectionScope, task: item });
    },
    loading: reading.loading, error: reading.error, retry: reading.retry,
  };
}
