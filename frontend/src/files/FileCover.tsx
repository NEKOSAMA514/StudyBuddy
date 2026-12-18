import { useState, type CSSProperties } from "react";
import type { LibraryFile, Video } from "../types";
import { Icon } from "../Icon";

// 没有可用平台封面时，保留按资料编号选色的文字封面。
const covers = [
  ["#efddb5", "#694526", "#b27a39"],
  ["#d2e3db", "#204c43", "#508570"],
  ["#efcbb6", "#743a25", "#b4613a"],
  ["#d9e1ec", "#263f5b", "#467695"],
  ["#e4d7e3", "#56304f", "#956181"],
  ["#e6e3ba", "#424d2d", "#778151"],
];

type CoverFile = Pick<LibraryFile, "id" | "filename" | "kind" | "note_title"> & Pick<Video, "media_info">;

export function FileCover({ file, noteTitle = file.note_title, imageAlt, compactVideo = false }: { file: CoverFile; noteTitle?: string | null; imageAlt?: string; compactVideo?: boolean }) {
  const { id, filename: name } = file;
  const video = file.kind !== "document";
  const thumbnail = video ? file.media_info?.thumbnail : null;
  const [failed, setFailed] = useState<string>();
  if (thumbnail && thumbnail !== failed) {
    return <span aria-hidden={imageAlt ? undefined : true} className="file-cover image-cover">
      <img key={thumbnail} src={thumbnail} alt={imageAlt || ""} loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(thumbnail)} />
    </span>;
  }
  const hash = Array.from(id).reduce((n, c) => Math.imul(n ^ c.codePointAt(0)!, 16777619) >>> 0, 2166136261);
  const [background, color, binding] = covers[hash % covers.length];
  const extension = name.match(/\.([a-z0-9]{1,8})$/i)?.[1];
  if (compactVideo) {
    return <span aria-hidden="true" className="file-cover compact-video-cover" style={{ background, color }}>
      <Icon name="film" /><span>{(file.media_info?.container || extension)?.toUpperCase() || "视频"}</span>
    </span>;
  }
  const title = noteTitle?.trim() || (extension ? name.slice(0, -extension.length - 1) : name);
  return <span aria-hidden="true" className="file-cover" title={title}
    style={{ background, color, "--binding": binding } as CSSProperties}>
    <span>{video && <Icon name="film" />}{extension?.toUpperCase() || (video ? "视频" : "文档")}</span>
    <strong>{title}</strong>
  </span>;
}
