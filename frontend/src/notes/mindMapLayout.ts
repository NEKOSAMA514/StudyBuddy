type Item = { title: string; children: Item[] };
export type MindMap = { topic: string; branches: Item[] };

export const mapFont = '"Segoe UI", "Microsoft YaHei", "Cambria Math", sans-serif';
type Run = { text: string; x: number; y: number; size: number };
type Label = { runs: Run[]; width: number; height: number; weight: number };
type Node = Label & { id: string; title: string; x: number; y: number; branch: number; depth: number; direction: number; expandable: boolean };
type Link = { path: string; branch: number; primary: boolean };

// 短公式和英文单词整体换行，长公式按基字符及其上下标换行。
function measure(ctx: CanvasRenderingContext2D, text: string, size: number, limit: number, padding: number): Label {
  const weight = padding ? 600 : 400;
  const small = Math.round(size * .68);
  const lineHeight = Math.ceil(size * (padding ? 1.4 : 1.55));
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
    ...run, x: run.x - (padding ? widths[i] : w) / 2, y: run.y - lines.length * lineHeight / 2,
  })));
  return { runs, width: w, height: h, weight };
}

// 路径只在当前版本内使用，重名的概念也能分别展开。
export function expandablePaths(items: Item[], parent = ""): string[] {
  return items.flatMap((item, i) => {
    const id = parent + i;
    return item.children.length ? [id, ...expandablePaths(item.children, id + ".")] : [];
  });
}

type Subtree = { node: Node; children: Subtree[]; height: number; gap: number };

export function bounds(nodes: Node[]) {
  const left = Math.min(...nodes.map(n => n.x - n.width / 2)) - 24;
  const top = Math.min(...nodes.map(n => n.y - n.height / 2)) - 24;
  const width = Math.ceil(Math.max(...nodes.map(n => n.x + n.width / 2)) - left + 24);
  const height = Math.ceil(Math.max(...nodes.map(n => n.y + n.height / 2)) - top + 24);
  return { left, top, width, height };
}

// 先按可见子树计算占用的高度，再放置父节点。窄屏改为纵向缩进，导出始终使用横向树。
export function layoutMap(tree: MindMap, opened: Set<string> | null, narrow: boolean) {
  const ctx = document.createElement("canvas").getContext("2d")!;
  ctx.fontKerning = "none";
  const root: Node = { ...measure(ctx, tree.topic, 19, narrow ? 210 : 168, 17),
    id: "root", title: tree.topic, x: 0, y: 0, depth: 0, branch: -1, direction: 0, expandable: false };
  const nodes = [root], links: Link[] = [];
  const dividers: { x: number; y: number; halfWidth: number; branch: number }[] = [];

  function stack(groups: Subtree[], gap: number) {
    return groups.reduce((sum, g) => sum + g.height, 0) + Math.max(0, groups.length - 1) * gap;
  }
  function build(item: Item, id: string, branch: number, depth: number): Subtree {
    const expandable = item.children.length > 0;
    const label = depth === 1 ? measure(ctx, item.title, 16, 160, 16)
      : expandable ? measure(ctx, item.title, 15, 160, 14) : measure(ctx, item.title, 15, narrow ? 184 : 226, 0);
    const node = { ...label, id, title: item.title, branch, depth, expandable, x: 0, y: 0, direction: 1 };
    const children = !opened || opened.has(id)
      ? item.children.map((child, i) => build(child, `${id}.${i}`, branch, depth + 1)) : [];
    const gap = children.some(child => child.children.length) ? 26 : 18;
    const span = stack(children, gap);
    const height = narrow ? label.height + (children.length ? 12 + span : 0) : Math.max(label.height, span);
    return { node, children, height, gap };
  }
  function place(group: Subtree, parent: Node, top: number, d: number) {
    const { node, children, height, gap } = group;
    const start = narrow ? parent.x - parent.width / 2 + 12 : parent.x + d * parent.width / 2;
    const end = start + d * (narrow ? 18 : node.depth === 1 ? 52 : 42);
    node.direction = d;
    node.x = end + d * node.width / 2;
    node.y = top + (narrow ? node.height : height) / 2;
    nodes.push(node);
    const mid = (start + end) / 2;
    const to = end - (node.expandable ? 0 : d * 7);
    const path = narrow
      ? `M${start} ${parent.y + parent.height / 2} V${node.y - 8} Q${start} ${node.y} ${to} ${node.y}`
      : `M${start} ${parent.y} C${mid} ${parent.y} ${mid} ${node.y} ${to} ${node.y}`;
    links.push({ path, branch: node.branch, primary: node.depth === 1 });
    let cursor = narrow ? top + node.height + 12 : node.y - stack(children, gap) / 2;
    // 同组分隔线对齐，个别长句不把装饰推离短要点。
    const dividerSpan = Math.min(128, Math.max(28, ...children.map(child => child.node.width)));
    for (const [i, child] of children.entries()) {
      place(child, node, cursor, d);
      if (i > 0 && !children[i - 1].node.expandable && !child.node.expandable) {
        const edge = child.node.x - d * child.node.width / 2;
        dividers.push({ x: edge + d * dividerSpan / 2, y: cursor - gap / 2,
          halfWidth: dividerSpan * .4, branch: node.branch });
      }
      cursor += child.height + gap;
    }
  }

  const groups = tree.branches.map((item, i) => build(item, String(i), i, 1));
  const split = Math.ceil(groups.length / 2);
  const sides = narrow ? [groups] : [groups.slice(0, split), groups.slice(split)];
  sides.forEach((side, i) => {
    const gap = narrow ? 16 : 32;
    let top = narrow ? root.height / 2 + 16 : -stack(side, gap) / 2;
    for (const group of side) {
      place(group, root, top, narrow || i === 1 ? 1 : -1);
      top += group.height + gap;
    }
  });
  return { links, nodes, dividers, ...bounds(nodes) };
}

export type MapLayout = ReturnType<typeof layoutMap>;
