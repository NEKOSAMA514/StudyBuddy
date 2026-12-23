"""解析共用 Markdown 正文，用于校验和可读纯文本导出。"""
import re
import json
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin

parser = MarkdownIt("commonmark").enable(["table", "strikethrough"])


def map_links(markdown, pattern, replace):
    """替换匹配链接，同时逐字保留行内代码和代码围栏。"""
    inline = re.compile(r"(?P<code>(?P<ticks>`+)(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`))|" + pattern)
    def plain(text):
        return inline.sub(lambda match: match.group() if match.group("code") else replace(match), text)
    lines, parts, cursor = markdown.splitlines(keepends=True), [], 0
    for token in parser.parse(markdown):
        if token.type in {"fence", "code_block"}:
            start, end = token.map
            parts.extend([plain("".join(lines[cursor:start])), "".join(lines[start:end])])
            cursor = end
    parts.append(plain("".join(lines[cursor:])))
    return "".join(parts)


# TXT 保留公式源码，防止普通 Markdown 转义吃掉矩阵换行、花括号等符号。
text_parser = MarkdownIt("commonmark").enable(["table", "strikethrough"]).use(
    dollarmath_plugin, allow_labels=False, double_inline=True)

math_parts = re.compile(
    r"(?P<code>(?P<ticks>`+)(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`))"
    r"|(?P<math>(?<![\\$])(?P<dollars>\${1,2})(?!\$)[\s\S]+?(?<!\\)(?P=dollars)(?!\$))"
    r"|(?<!\\)\\\[(?P<display>[\s\S]+?)\\\]"
    r"|(?<!\\)\\\((?P<inline>[\s\S]+?)\\\)"
    r"|(?P<chem>(?<!\\)\\ce\{)")

table_separator = re.compile(r"(?<!\\)\|")


def _skip_display_math(state, start, end, silent):
    """在标题解析时把完整的独立公式当作一个块，即使它紧接上一段。"""
    pos = state.bMarks[start] + state.tShift[start]
    if state.level or state.is_code_block(start) or not state.src.startswith(("$$", r"\["), pos):
        return False
    match = math_parts.match(state.src, pos, state.eMarks[end - 1])
    if not match:
        return False
    if not silent:
        state.line = start + 1 + state.src.count("\n", pos, match.end())
    return True


heading_parser = MarkdownIt("commonmark").enable("table")
heading_parser.block.ruler.before("fence", "display_math", _skip_display_math, {"alt": ["paragraph"]})


def normalize_heading_levels(markdown: str, target_level: int) -> str:
    """将正文最高的顶层标题移到目标级别，保留其他标题的相对深度。"""
    if not 1 <= target_level <= 6:
        raise ValueError("target_level must be between 1 and 6")
    headings = [token for token in heading_parser.parse(markdown) if token.type == "heading_open" and token.level == 0]
    if not headings:
        return markdown
    shift = target_level - min(int(token.tag[1:]) for token in headings)
    if not shift:
        return markdown

    # 按 Markdown 的行界限保留原换行符。倒序替换，避免多行下划线标题改变后续位置。
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", markdown)
    for token in reversed(headings):
        start, end = token.map
        level = min(6, int(token.tag[1:]) + shift)
        if token.markup.startswith("#"):
            lines[start] = lines[start].replace(token.markup, "#" * level, 1)
        elif level <= 2:
            lines[end - 1] = lines[end - 1].replace(token.markup, "=" if level == 1 else "-")
        else:
            title = " ".join(line.strip(" \t\r\n") for line in lines[start:end - 1])
            # 下划线标题末尾的独立井号是标题文字；转成 ATX 后仍按字面显示。
            title = re.sub(r"(?<!\S)(#+)$", r"\\\1", title)
            underline = lines[end - 1]
            newline = underline[len(underline.rstrip("\r\n")):]
            lines[start:end] = ["#" * level + " " + title + newline]
    return "".join(lines)


def protect_table_math(row, width):
    def column_count(value):
        cells = table_separator.split(value.strip().lstrip("> \t"))
        return len(cells) - (not cells[0]) - (not cells[-1])

    # 只修复超出表头列数的行，避免把金额等普通单元格之间的分隔符当作公式。
    if column_count(row) <= width:
        return row

    def protect(match):
        if match.group("math") or match.group("inline"):
            return table_separator.sub(lambda _: r"\vert ", match[0])
        return match[0]

    repaired = math_parts.sub(protect, row)
    return repaired if column_count(repaired) == width else row


def normalize_math(markdown):
    """规范公式定界符与表格内的竖线，仅构造显示/导出副本。"""
    def display(value, indent):
        # 列表内的公式正文和结束定界符必须保留同一层缩进。
        lines = value.strip().splitlines()
        body = "\n".join(indent + (line.removeprefix(indent) if i else line) for i, line in enumerate(lines))
        return "$$\n" + body + "\n" + indent + "$$"

    def plain(text):
        parts, cursor = [], 0
        while match := math_parts.search(text, cursor):
            start, end = match.span()
            parts.append(text[cursor:start])
            value = match.group()
            if match.group("chem"):
                depth = 1
                while end < len(text) and depth:
                    if text[end] == "\\":
                        end += 2
                        continue
                    depth += (text[end] == "{") - (text[end] == "}")
                    end += 1
                value = text[start:end]
                if depth:
                    parts.append(value)
                    cursor = end
                    continue
            line_start = text.rfind("\n", 0, start) + 1
            line_end = text.find("\n", end)
            standalone = not text[line_start:start].strip() and not text[end:line_end if line_end >= 0 else len(text)].strip()
            indent = text[line_start:start] if standalone else ""
            if match.group("display") is not None:
                value = display(match.group("display"), indent) if indent else "\n" + display(match.group("display"), "") + "\n"
            elif match.group("inline") is not None:
                value = "$" + match.group("inline").strip() + "$"
            elif match.group("chem"):
                value = display(value, indent) if standalone else "$" + value + "$"
            elif match.group("math") and match.group("dollars") == "$$" and standalone:
                value = display(value[2:-2], indent)
            parts.append(value)
            cursor = end
        return "".join(parts) + text[cursor:]

    lines, parts, cursor = markdown.splitlines(keepends=True), [], 0
    for token in parser.parse(markdown):
        if token.type == "table_open":
            start, end = token.map
            width = sum("-" in cell for cell in lines[start + 1].split("|"))
            for row in range(start + 2, end):
                lines[row] = protect_table_math(lines[row], width)
        elif token.type in {"fence", "code_block", "html_block"}:
            start, end = token.map
            parts.extend([plain("".join(lines[cursor:start])), "".join(lines[start:end])])
            cursor = end
    parts.append(plain("".join(lines[cursor:])))
    return "".join(parts)


def validate_markdown(markdown):
    if not has_markdown_body(markdown):
        raise ValueError("chapter_needs_body_content")
    for token in parser.parse(markdown):
        if token.type == "html_block" and re.search(r"<!--\s*(chapter|summary|evidence|issue)\s*:", token.content):
            raise ValueError("internal_marker_in_body")
        if token.type == "inline":
            for child in token.children or []:
                if child.type == "html_inline" and re.search(r"<!--\s*(chapter|summary|evidence|issue)\s*:", child.content):
                    raise ValueError("internal_marker_in_body")
                if child.type == "text" and re.search(r"(?:\[(?:E\d+)(?:\s*[,，]\s*E\d+)*\]|(?:证据|evidence)\s*[:：]?\s*E\d+)", child.content, re.I):
                    raise ValueError("evidence_reference_in_body")


def has_markdown_body(markdown):
    heading = False
    for token in parser.parse(markdown):
        if token.type in {"heading_open", "heading_close"}:
            heading = token.type == "heading_open"
        elif token.type in {"fence", "code_block"} and token.content.strip():
            return True
        elif token.type == "inline" and not heading and inline_text(token.children).strip():
            return True
    return False


def inline_text(children, *, include_link_urls=True):
    parts, links = [], []
    for token in children or []:
        if token.type in {"text", "code_inline"}:
            parts.append(token.content)
        elif token.type in {"math_inline", "math_inline_double"}:
            parts.append(token.markup + token.content + token.markup)
        elif token.type in {"softbreak", "hardbreak"}:
            parts.append("\n")
        elif token.type == "link_open":
            links.append((token.attrGet("href"), len(parts)))
        elif token.type == "link_close":
            href, start = links.pop()
            if include_link_urls and href and "".join(parts[start:]) != href:
                parts.append(f" ({href})")
    return "".join(parts)


def markdown_text(markdown, *, include_link_urls=True):
    lines, lists, cells, prefix = [], [], None, ""
    for token in text_parser.parse(markdown):
        if token.type in {"bullet_list_open", "ordered_list_open"}:
            lists.append(None if token.type == "bullet_list_open" else int(token.attrGet("start") or 1))
        elif token.type in {"bullet_list_close", "ordered_list_close"}:
            lists.pop()
        elif token.type == "list_item_open":
            prefix = "  " * (len(lists) - 1) + ("- " if lists[-1] is None else f"{lists[-1]}. ")
            if lists[-1] is not None:
                lists[-1] += 1
        elif token.type == "tr_open":
            cells = []
        elif token.type == "tr_close":
            lines.append(" | ".join(cells))
            cells = None
        elif token.type == "inline":
            text = inline_text(token.children, include_link_urls=include_link_urls)
            if cells is not None:
                cells.append(text)
            else:
                lines.append(prefix + text)
                prefix = ""
        elif token.type in {"fence", "code_block"}:
            lines.append(token.content.rstrip("\n"))
            lines.append("")
            prefix = ""
        elif token.type == "math_block":
            lines.extend([prefix + token.markup + token.content + token.markup, ""])
            prefix = ""
        elif token.type in {"paragraph_close", "heading_close", "table_close", "blockquote_close"}:
            if lines and lines[-1] and not lists:
                lines.append("")
    return "\n".join(lines).strip("\n")


# 解析章节与摘要协议标记，将唯一 Markdown 正文交给后续结构校验。
def parse_chapters(content):
    lines = content.splitlines(keepends=True)
    chapters, current, cursor = [], None, 0

    def body(end):
        text = "".join(lines[cursor:end]).strip()
        if current is not None:
            current["markdown"] += ("\n\n" if current["markdown"] and text else "") + text
        elif text:
            raise ValueError("markdown_requires_chapter_marker")

    for token in parser.parse(content):
        if token.type != "html_block" or token.level != 0:
            continue
        marker = re.fullmatch(r"<!--\s*(chapter|summary|issue|visuals)\s*:(.*?)\s*-->",
                              token.content.strip(), re.S)
        if marker is None:
            continue
        body(token.map[0])
        kind, value = marker.group(1), marker.group(2).strip()
        if kind == "chapter":
            current = {"chapter_id": value, "summary": "", "markdown": "", "issues": []}
            chapters.append(current)
        elif current is None:
            raise ValueError("markdown_requires_chapter_marker")
        elif kind == "summary":
            if current["summary"] or current["markdown"]:
                current["protocol_error"] = "markdown_summary_must_precede_body_once"
            else:
                current["summary"] = value
        elif kind == "visuals":
            try:
                suggestions = json.loads(value)
                if isinstance(suggestions, list):
                    candidates = current.setdefault("visuals", [])
                    candidates.extend(suggestions[:2 - len(candidates)])
            except (ValueError, RecursionError):
                pass
        else:
            try:
                issue = json.loads(value)
                if not isinstance(issue, dict):
                    raise ValueError("markdown_issue_requires_object")
                current["issues"].append({"kind": "source_issue", **issue})
            except ValueError:
                current["issues"].append({"invalid_marker": value})
        cursor = token.map[1]
    body(len(lines))
    return {"chapters": chapters}
