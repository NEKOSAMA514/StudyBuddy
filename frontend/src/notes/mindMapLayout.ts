export type MindMap = { topic: string; branches: { title: string; points: string[] }[] };

export const mapFont = '"Segoe UI", "Microsoft YaHei", "Cambria Math", sans-serif';
type Run = { text: string; x: number; y: number; size: number };
type Label = { runs: Run[]; width: number; height: number; weight: number };
type Node = Label & { x: number; y: number; branch?: number; direction: number };
type Link = { path: string; branch: number; primary: boolean };

// 短公式和英文单词整体换行，长公式按基字符及其上下标换行。
function measure(ctx: CanvasRenderingContext2D, text: string, size: number, limit: number, padding: number): Label {
  const weight = padding ? 600 : 400;
  const small = Math.round(size * .68);
  const lineHeight = Math.ceil(size * 1.65);
  const lines: Run[][] = [[]];
  const widths = [0];
  function width(value: string, px: number) {
    ctx.font = `${weight} ${px}px ${mapFont}`;
    return ctx.measureText(value).width;
  }
  // 中英文混排按实测宽度估算行数，整词和公式仍可使用完整行宽。
  let lineWidth = limit;
  if (!text.includes("\\(")) {
    const units = width(text, size) / size;
    const rows = Math.ceil(units / Math.floor(limit / size));
    if (rows > 1) lineWidth = Math.min(limit, Math.ceil(units / rows) * size);
  }
  function atom(base: string, sub = "", sup = "") {
    const normal = width(base, size);
    return { base, sub, sup, normal, length: normal + Math.max(sub ? width(sub, small) : 0, sup ? width(sup, small) : 0) };
  }
  function wrap(length: number) {
    if (widths[widths.length - 1] + length > lineWidth && widths[widths.length - 1]) {
      lines.push([]);
      widths.push(0);
    }
  }
  function append({ base, sub, sup, normal, length }: ReturnType<typeof atom>) {
    if (!/^[，、。？！：；）]/u.test(base)) wrap(length);
    const i = lines.length - 1;
    if (!widths[i] && base === " ") return;
    const x = widths[i], y = lineHeight * (i + .5) + size * .34;
    const last = lines[i].at(-1);
    if (last?.size === size) last.text += base;
    else lines[i].push({ text: base, x, y, size });
    if (sub) lines[i].push({ text: sub, x: x + normal, y: y + size * .24, size: small });
    if (sup) lines[i].push({ text: sup, x: x + normal, y: y - size * .48, size: small });
    widths[i] += length;
  }
  for (const [index, part] of text.replace(/\s+/g, " ").split(/\\\((.*?)\\\)/g).entries()) {
    if (index % 2) {
      const formula = Array.from(part.matchAll(/(.)(?:([_^])\{([^{}]+)\})?(?:([_^])\{([^{}]+)\})?/gu), m =>
        atom(m[1], m[2] === "_" ? m[3] : m[4] === "_" ? m[5] : "", m[2] === "^" ? m[3] : m[4] === "^" ? m[5] : ""));
      const length = formula.reduce((sum, a) => sum + a.length, 0);
      if (length <= limit) wrap(length);
      formula.forEach(append);
    } else {
      for (const [word] of part.matchAll(/[A-Za-z0-9]+|./gu)) {
        const token = atom(word);
        if (token.length <= limit) append(token);
        else for (const char of word) append(atom(char));
      }
    }
  }
  const w = Math.ceil(Math.max(...widths)) + padding * 2;
  const h = lines.length * lineHeight + padding;
  const runs = lines.flatMap((line, i) => line.map(run => ({
    ...run, x: run.x - widths[i] / 2, y: run.y - lines.length * lineHeight / 2,
  })));
  return { runs, width: w, height: h, weight };
}

// 布局使用导图自身的坐标系，视口的拖动和缩放不参与计算，导出复用同一组节点和连线。
export function layoutMap(tree: MindMap, folded: Set<number>, narrow: boolean) {
  const ctx = document.createElement("canvas").getContext("2d")!;
  ctx.fontKerning = "none";
  const root = measure(ctx, tree.topic, 19, narrow ? 210 : 168, 17);
  const groups = tree.branches.map(({ title, points }, index) => {
    const branch = measure(ctx, title, 16, narrow ? 96 : 138, 16);
    const leaves = folded.has(index) ? [] : points.map(point => measure(ctx, point, 15, narrow ? 164 : 212, 0));
    const total = leaves.reduce((sum, leaf) => sum + leaf.height + 14, 0) - 14;
    return { index, branch, leaves, total, height: Math.max(branch.height, total) };
  });
  const nodes: Node[] = [], links: Link[] = [];
  const split = Math.ceil(groups.length / 2);
  const sides = narrow ? [groups] : [groups.slice(0, split), groups.slice(split)];
  const gap = narrow ? 22 : 40;
  const rootY = narrow ? root.height / 2 : 0;
  const rootX = narrow ? root.width / 2 : 0;
  nodes.push({ ...root, x: rootX, y: rootY, direction: 0 });
  sides.forEach((side, s) => {
    const d = narrow || s === 1 ? 1 : -1;
    let top = narrow ? root.height + 22 : -(side.reduce((sum, g) => sum + g.height + gap, 0) - gap) / 2;
    for (const { index, branch, leaves, total, height } of side) {
      const y = top + height / 2;
      const start = narrow ? 22 : d * (root.width / 2 + 52);
      const end = start + d * branch.width;
      nodes.push({ ...branch, branch: index, direction: d, x: start + d * branch.width / 2, y });
      const edge = d * root.width / 2;
      const mid = (edge + start) / 2;
      links.push({ branch: index, primary: true, path: narrow
        ? `M6 ${rootY} V${y - 12} Q6 ${y} ${start} ${y}`
        : `M${edge} 0 C${mid} 0 ${mid} ${y} ${start} ${y}` });
      let cursor = y - total / 2;
      for (const leaf of leaves) {
        const cy = cursor + leaf.height / 2;
        const bend = end + d * 18;
        nodes.push({ ...leaf, branch: index, direction: 0, x: end + d * (39 + leaf.width / 2), y: cy });
        links.push({ branch: index, primary: false,
          path: `M${end} ${y} C${bend} ${y} ${bend} ${cy} ${end + d * 32} ${cy}` });
        cursor += leaf.height + 14;
      }
      top += height + gap;
    }
  });
  const left = Math.min(...nodes.map(n => n.x - n.width / 2)) - 24;
  const top = Math.min(...nodes.map(n => n.y - n.height / 2)) - 24;
  const width = Math.ceil(Math.max(...nodes.map(n => n.x + n.width / 2)) - left + 24);
  const height = Math.ceil(Math.max(...nodes.map(n => n.y + n.height / 2)) - top + 24);
  return { links, nodes, left, top, width, height };
}

export type MapLayout = ReturnType<typeof layoutMap>;
