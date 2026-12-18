"""全局整理只编排引用，正文和定位均从已校验的分段原稿组装。"""
from collections import Counter
import re
from ..analysis.markdown import heading_parser, markdown_text, map_links
from .schemas import ConciseArrangement, source_time_ranges
from .timestamps import plain_timestamps, TIME_LINK


def section_catalog(chapters, evidence):
    catalog = {}
    for chapter in chapters:
        markdown = chapter["markdown"]
        lines = markdown.splitlines(keepends=True)
        headings = [t for t in heading_parser.parse(markdown)
                    if t.type == "heading_open" and t.level == 0 and t.tag == "h2"]
        anchors = iter(chapter["time_anchor_ids"])
        def located(text):
            records = []
            def consume(match):
                records.append(evidence[next(anchors)])
                return match.group()
            map_links(text, TIME_LINK, consume)
            return records
        # 非标准分段作为整体参编，不能丢掉第一个标题之前的正文。
        if not headings or "".join(lines[:headings[0].map[0]]).strip():
            key = chapter["chapter_id"] + ".1"
            catalog[key] = ({"id": key, "title": chapter["title"],
                             "point": markdown_text(plain_timestamps(markdown))[:180]}, markdown, chapter, located(markdown))
            continue
        for i, heading in enumerate(headings):
            start, body = heading.map
            end = headings[i + 1].map[0] if i + 1 < len(headings) else len(lines)
            text = "".join(lines[start:end]).rstrip()
            key = f"{chapter['chapter_id']}.{i + 1}"
            title = markdown_text(plain_timestamps("".join(lines[start:body]))).strip()
            point = markdown_text("".join(lines[body:end]), include_link_urls=False).strip()[:180]
            catalog[key] = ({"id": key, "title": title, "point": point}, text, chapter, located(text))
    return catalog


def assemble(raw, catalog):
    plan = ConciseArrangement.model_validate(raw).model_dump()
    ids = [key for group in plan["groups"] for key in group["sections"]]
    if Counter(ids) != Counter(catalog.keys()):
        raise ValueError("each_section_must_appear_exactly_once")
    for title in [plan["title"], *(group["title"] for group in plan["groups"])]:
        if len(title.splitlines()) != 1 or re.search(r"(?:#(?:source|video-time)-|(?<![A-Za-z0-9])S[0-9]+\.[0-9]+(?![0-9]))", title):
            raise ValueError("titles_must_not_include_section_ids_or_source_links")
    chapters = []
    for group in plan["groups"]:
        members = [catalog[key] for key in group["sections"]]
        sources = {c["chapter_id"]: c for _, _, c, _ in members}.values()
        intervals = source_time_ranges(item for _, _, _, records in members for item in records)
        chapters.append({"chapter_id": "G-" + group["sections"][0].replace(".", "-"), "title": group["title"],
            "markdown": "\n\n".join(text for _, text, _, _ in members), "section_keys": group["sections"],
            "evidence_ids": list(dict.fromkeys(i for c in sources for i in c["evidence_ids"])),
            "time_ranges": intervals, "start_seconds": min(r["start_seconds"] for r in intervals),
            "end_seconds": max(r["end_seconds"] for r in intervals),
            "timestamp_basis": "speech" if any(r["timestamp_basis"] == "speech" for r in intervals) else "frame"})
    return plan, chapters
