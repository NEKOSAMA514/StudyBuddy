import type { Element, Root } from "hast";

// 为每份 Markdown 的标题和脚注添加独立作用域，避免锚点相互冲突。
export function markdownAnchors(prefix: string, numberedHeadings = false, headingOffset = 0) {
  return () => (tree: Root) => {
    const elements: Element[] = [];
    function collect(parent: Root | Element) {
      for (const child of parent.children) if (child.type === "element") {
        elements.push(child);
        collect(child);
      }
    }
    function text(node: Element): string {
      return node.children.map(child => child.type === "text" ? child.value : child.type === "element" ? text(child) : "").join("");
    }
    collect(tree);
    const ids = new Map<string, string>();
    const slugs = new Map<string, number>();
    let headingIndex = 0;
    for (const element of elements) {
      // 脚注生成的二级标题没有原文位置，仅为正文中的二级标题编号。
      if (numberedHeadings && element.tagName === "h2" && element.position) element.properties.dataNoteHeading = ++headingIndex;
      if (headingOffset && element.position && /^h[1-6]$/.test(element.tagName)) {
        // Markdown 仍按原始级别排版和编号，无障碍层级相对笔记标题或分组计算。
        element.properties.ariaLevel = Math.min(6, Number(element.tagName[1]) + headingOffset);
      }
      if (/^h[1-6]$/.test(element.tagName) && !element.properties.id) {
        const slug = text(element).trim().toLowerCase().replace(/[^\p{L}\p{N}_\s-]/gu, "").replace(/\s/g, "-");
        const count = slugs.get(slug) || 0;
        slugs.set(slug, count + 1);
        element.properties.id = count ? `${slug}-${count}` : slug;
      }
      const id = element.properties.id;
      if (typeof id === "string") {
        const scoped = prefix + id;
        ids.set(id, scoped);
        element.properties.id = scoped;
      }
    }
    function resolve(id: string) {
      if (ids.has(id)) return ids.get(id);
      try { return ids.get(decodeURIComponent(id)); } catch { return undefined; }
    }
    for (const element of elements) {
      const href = element.properties.href;
      if (typeof href === "string" && href.startsWith("#")) {
        const target = resolve(href.slice(1));
        if (target) element.properties.href = `#${target}`;
      }
      const describedBy = element.properties.ariaDescribedBy;
      if (Array.isArray(describedBy)) element.properties.ariaDescribedBy = describedBy.map(id => resolve(String(id)) || id);
    }
  };
}

/** Place each figure after its source block, without splitting the Markdown or renumbering headings. */
export function inlineVisualAnchors(markdown: string, visuals: { anchor: string }[]) {
  const anchors = visuals.map(({ anchor }, index) => {
    const start = anchor ? markdown.indexOf(anchor) : -1;
    return start >= 0 && markdown.lastIndexOf(anchor) === start ? { start, end: start + anchor.length, index } : null;
  });
  return () => (tree: Root) => {
    tree.children = tree.children.flatMap(child => {
      if (child.type !== "element" || !["p", "ul", "ol", "table", "blockquote", "pre"].includes(child.tagName)) return [child];
      const { start, end } = child.position || {};
      const figures: Element[] = [];
      for (const a of anchors) if (a && start?.offset != null && end?.offset != null && start.offset <= a.start && a.end <= end.offset)
        figures.push({ type: "element", tagName: "figure", properties: { dataInlineVisual: a.index }, children: [] });
      return [child, ...figures];
    });
  };
}
