import type { Element, Root } from "hast";
import type { InlineVisualSpec } from "./InlineVisual";
import { positionReplacementSource, positionComparisonSource } from "./RelativePosition";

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
export function inlineVisualAnchors(markdown: string, visuals: InlineVisualSpec[]) {
  const anchors = visuals.map((visual, index) => {
    const {anchor}=visual;
    const start = anchor ? markdown.indexOf(anchor) : -1;
    const proposed=visual.kind==="position" && visual.presentation!==undefined;
    const replacement=proposed && visual.kind==="position" && visual.presentation?.mode==="replace";
    const comparison=proposed && visual.kind==="position" && visual.presentation?.mode==="compare";
    if (proposed && visual.kind==="position" && !(replacement ? positionReplacementSource(visual) : comparison ? positionComparisonSource(visual) : false)) return null;
    return start >= 0 && markdown.lastIndexOf(anchor) === start ? { start, end: start + anchor.length, index, replacement, comparison } : null;
  });
  return () => (tree: Root) => {
    tree.children = tree.children.flatMap(child => {
      if (child.type !== "element" || !["p", "ul", "ol", "table", "blockquote", "pre"].includes(child.tagName)) return [child];
      const { start, end } = child.position || {};
      const figures: Element[] = [];
      const matches=anchors.filter(a=>a && start?.offset!=null && end?.offset!=null && start.offset<=a.start && a.end<=end.offset);
      const replacements=matches.filter(a=>a?.replacement);
      for (const a of matches) if (a && !a.replacement && (!a.comparison || child.tagName==="p" && child.children.some(n=>n.type==="text" && n.position?.start.offset!=null && n.position?.end.offset!=null && n.position.start.offset<=a.start && a.end<=n.position.end.offset && markdown.slice(n.position.start.offset,n.position.end.offset)===n.value)))
        figures.push({ type:"element", tagName:"figure", properties:{dataInlineVisual:a.index},children:[] });
      // Only replace a unique, complete plain-text range in a top-level p.
      // If the browser parser cannot prove the range exactly, show the original
      // as usual and do not append a duplicate intended for replacement.
      if (child.tagName==="p" && replacements.length===1 && replacements[0]) {
        const a=replacements[0];
        const preceding=markdown.slice(start?.offset ?? 0,a.start).trimEnd();
        if (!preceding || /[。！？.!?]$/.test(preceding)) {
          const i=child.children.findIndex(n=>n.type==="text" && n.position?.start.offset!=null && n.position?.end.offset!=null && n.position.start.offset<=a.start && a.end<=n.position.end.offset && markdown.slice(n.position.start.offset,n.position.end.offset)===n.value);
          const text=child.children[i];
          if (text?.type==="text" && text.position?.start.offset!=null) {
            const left=a.start-text.position.start.offset, right=a.end-text.position.start.offset;
            const before=[...child.children.slice(0,i),{type:"text" as const,value:text.value.slice(0,left)}];
            const after=[{type:"text" as const,value:text.value.slice(right)},...child.children.slice(i+1)];
            const meaningful=(nodes:Element["children"])=>nodes.some(n=>n.type!=="text"||!!n.value.trim());
            const alternate:Element={type:"element",tagName:"figure",properties:{dataInlineVisual:a.index,dataVisualReplacement:true},children:[]};
            return [...(meaningful(before)?[{...child,children:before}]:[]),alternate,...(meaningful(after)?[{...child,children:after}]:[]),...figures];
          }
        }
      }
      return [child, ...figures];
    });
  };
}
