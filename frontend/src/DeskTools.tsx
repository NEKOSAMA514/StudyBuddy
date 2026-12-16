import { useEffect, useId, useRef, useState } from "react";
import { Icon } from "./Icon";
import { noteCenterLink } from "./navigation";

export function Brand({ onClick }: { onClick?: () => void }) {
  return <a className="brand" href="#" aria-label="StudyBuddy 工作台" onClick={onClick}>
    <img src="/favicon.svg" width="36" height="36" alt="" />
    <span>Study<span>Buddy</span></span>
  </a>;
}

const papers = { light: "暖纸", white: "白纸", dark: "夜读" } as const;
type Paper = keyof typeof papers;

// 旧偏好 light / dark 仍能直接切换，纸色菜单另提供白纸。
export function PaperSwitch() {
  const [paper, setPaper] = useState<Paper>(() => {
    const value = document.documentElement.dataset.theme;
    return value === "white" || value === "dark" ? value : "light";
  });
  const id = useId();
  const title = paper === "dark" ? "切换到亮色模式" : "切换到暗色模式";
  function select(next: Paper) {
    document.documentElement.dataset.theme = next;
    setPaper(next);
    try { localStorage.setItem("studybuddy-theme", next); } catch { /* 仍允许本页切换。 */ }
  }
  return <div className="topbar-theme">
    <button type="button" className="theme-toggle" aria-label={title} title={title}
      onClick={() => select(paper === "dark" ? "light" : "dark")}>
      <Icon name={paper === "dark" ? "moon" : "sun"} />
    </button>
    <button type="button" className="theme-more" popoverTarget={id}
      aria-label={"显示主题 · " + papers[paper]} title="显示主题">
      <Icon name="down" /><Icon className="theme-compact" name={paper === "dark" ? "moon" : "sun"} />
    </button>
    <div id={id} className="paper-menu" popover="auto" role="group" aria-label="显示主题">
      {(Object.keys(papers) as Paper[]).map(key =>
        <button key={key} type="button" aria-pressed={paper === key} onClick={event => {
          select(key);
          event.currentTarget.parentElement?.hidePopover();
        }}><span data-paper={key} />{papers[key]}</button>)}
    </div>
  </div>;
}

// 一条搜索入口。小屏平时只显示放大镜，展开后独占顶栏。
export function DeskSearch({ query, page, onSubmit }: { query: string; page?: number; onSubmit: () => void }) {
  const field = useRef<HTMLInputElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(query);
  useEffect(() => { setValue(query); }, [query, page]);
  function focus() {
    setOpen(true);
    requestAnimationFrame(() => { field.current?.focus(); field.current?.select(); });
  }
  function dismiss() {
    setOpen(false);
    setValue(query);
    field.current?.blur();
    trigger.current?.focus();
  }
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k" ||
        event.altKey || document.querySelector("dialog[open], .sidebar-open")) return;
      event.preventDefault();
      focus();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);
  return <form role="search" className={"desk-search" + (open ? " expanded" : "")}
    onKeyDown={event => { if (event.key === "Escape") dismiss(); }}
    onSubmit={event => {
      event.preventDefault();
      const next = noteCenterLink({ view: "search", query: value.trim(), page: 1 });
      if (location.hash === next) onSubmit();
      else location.hash = next;
      setOpen(false);
      window.scrollTo(0, 0);
    }}>
    <button type="button" ref={trigger} className="search-open" aria-label="打开搜索" onClick={focus}><Icon name="search" /></button>
    <div className="desk-field">
      <button type="submit" aria-label="搜索"><Icon name="search" /></button>
      <input type="search" maxLength={200} value={value} onChange={event => setValue(event.target.value)}
        placeholder="搜索笔记或文件" aria-label="搜索笔记或文件" autoComplete="off" ref={field} />
      {value ? <button type="button" aria-label="清空搜索" onClick={() => {
        setValue(""); field.current?.focus();
        if (query) location.hash = noteCenterLink({ view: "search", query: "", page: 1 });
      }}><Icon name="close" /></button> : <kbd>Ctrl K</kbd>}
    </div>
    <button type="button" className="search-dismiss" onClick={dismiss}>取消</button>
  </form>;
}
