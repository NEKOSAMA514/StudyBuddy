import { FileCover } from "../files/FileCover";
import type { LibraryFile, Video } from "../types";
import { clock } from "../util/time";

export type SetupSource = Pick<LibraryFile, "id" | "filename" | "kind" | "note_title"> & Pick<Video, "media_info"> & {
  duration?: number | null; format?: string;
};

export function GenerationSource({ file, characters }: { file: SetupSource; characters?: number | null }) {
  const meta = [file.kind === "document" ? (file.format?.toUpperCase() || "文档") : "视频",
    file.duration != null && Number.isFinite(file.duration) ? clock(file.duration) : null,
    characters != null ? `${characters.toLocaleString()} 字符` : null];
  return <section aria-label="资料信息" className="generation-source" data-kind={file.kind ?? "video"}>
    <FileCover file={file} />
    <div><strong title={file.filename}>{file.note_title?.trim() || file.filename}</strong>
      <small>{meta.filter(Boolean).join(" · ")}</small></div>
  </section>;
}
