import type { CSSProperties } from "react";
import { Icon } from "../Icon";

// 按原稿的自定义资料封面规则稳定选色；文件名不用于地址，也不额外加载正文或媒体。
const covers = [
  ["#efddb5", "#694526", "#b27a39"],
  ["#d2e3db", "#204c43", "#508570"],
  ["#efcbb6", "#743a25", "#b4613a"],
  ["#d9e1ec", "#263f5b", "#467695"],
  ["#e4d7e3", "#56304f", "#956181"],
  ["#e6e3ba", "#424d2d", "#778151"],
];

export function FileCover({ id, name, video }: { id: string; name: string; video: boolean }) {
  const hash = Array.from(id).reduce((n, c) => Math.imul(n ^ c.codePointAt(0)!, 16777619) >>> 0, 2166136261);
  const [background, color, binding] = covers[hash % covers.length];
  const extension = name.match(/\.([a-z0-9]{1,8})$/i)?.[1];
  return <span aria-hidden="true" className="file-cover"
    style={{ background, color, "--binding": binding } as CSSProperties}>
    <span>{video && <Icon name="film" />}{extension?.toUpperCase() || (video ? "视频" : "文档")}</span>
    <strong>{extension ? name.slice(0, -extension.length - 1) : name}</strong>
  </span>;
}
