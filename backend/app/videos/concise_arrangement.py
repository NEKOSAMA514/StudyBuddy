"""全局整理只编排引用，正文和定位均从已校验的分段原稿组装。"""
from collections import Counter
import re
from ..analysis.markdown import heading_parser, markdown_text, map_links
from ..analysis.inline_visuals import checked_visuals, note_evidence_passages, note_visual_evidence_present
from ..analysis.visual_material import video_visual_sources, note_metadata_passages
from .schemas import ConciseArrangement, source_time_ranges
from .timestamps import plain_timestamps, TIME_LINK


def check_editorial_title(title):
    if re.search(r"(?:精读摘要|简洁笔记|视频摘要|小节编排)的?(?:阅读顺序|主题分组|小节编号)", title):
        raise ValueError("use_content_title_not_editorial_instructions")


def _arranged_titles(plan):
    return note_metadata_passages({"note_style": "concise", "title": plan["title"], "chapters": plan["groups"]})


def _arranged_passages(plan, catalog):
    return (*_arranged_titles(plan), *(p for group in plan["groups"]
             for p in note_evidence_passages("\n\n".join(catalog[key][1] for key in group["sections"]))))


def section_catalog(chapters, evidence, *, legacy=False, point_limit=480, arrangement=None):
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
        # 旧编排曾把有引言的整段当作一个编号；按原协议核验已保存结果。
        if not headings or (legacy and "".join(lines[:headings[0].map[0]]).strip()):
            key = chapter["chapter_id"] + ".1"
            catalog[key] = ({"id": key, "title": chapter["title"],
                             "point": markdown_text(plain_timestamps(markdown))[:180], "keep": True}, markdown, chapter, located(markdown))
            continue
        for i, heading in enumerate(headings):
            start, body = heading.map
            end = headings[i + 1].map[0] if i + 1 < len(headings) else len(lines)
            prefix = "".join(lines[:start]) if i == 0 and not legacy else ""
            heading_text = "".join(lines[start:body])
            body_text = "".join(lines[body:end])
            text = (prefix + heading_text + body_text).rstrip()
            records = located(text)  # 按原稿顺序绑定来源，再移动引言。
            if prefix.strip() and not any(t.type == "heading_open" for t in heading_parser.parse(prefix)):
                text = "\n\n".join(s.strip("\r\n") for s in (heading_text, prefix, body_text) if s.strip())
            key = f"{chapter['chapter_id']}.{i + 1}"
            title = markdown_text(map_links(heading_text, TIME_LINK, lambda _: "")).strip()
            point = markdown_text(prefix + body_text, include_link_urls=False).strip()
            entry = {"id": key, "title": title, "point": point[:point_limit]}
            if len(point) > point_limit or not point:
                entry["keep"] = True  # 仅凭截断预览不能判定整节可删。
            catalog[key] = (entry, text, chapter, records)
    if any("visuals" in chapter for chapter in chapters):
        # Validate note citations against the exact final displayed groups when
        # the arrangement is known, not a source order that may omit/move text.
        passages = (_arranged_passages(ConciseArrangement.model_validate(arrangement).model_dump(), catalog)
                    if arrangement is not None else tuple(
                        p for chapter in chapters for p in note_evidence_passages(chapter["markdown"])))
        verified = {}
        for chapter in chapters:
            if "visuals" in chapter:
                source_texts = video_visual_sources(chapter, evidence)
                verified[chapter["chapter_id"]] = {**chapter, "visuals": checked_visuals(
                    chapter["visuals"], chapter["markdown"], source_texts, note_passages=passages)}
        catalog = {key: (entry, text, verified.get(chapter["chapter_id"], chapter), records)
                   for key, (entry, text, chapter, records) in catalog.items()}
    return catalog


def assemble(raw, catalog, *, legacy=False):
    plan = ConciseArrangement.model_validate(raw).model_dump()
    ids = [key for group in plan["groups"] for key in group["sections"]]
    omitted = plan["omitted"]
    if legacy and omitted:
        raise ValueError("legacy_arrangement_cannot_omit_sections")
    if Counter(ids + omitted) != Counter(catalog.keys()):
        raise ValueError("each_section_must_appear_exactly_once")
    if any(catalog[key][0].get("keep") for key in omitted):
        raise ValueError("keep_sections_with_incomplete_preview")
    passages = _arranged_passages(plan, catalog)
    for title in [plan["title"], *(group["title"] for group in plan["groups"])]:
        if not legacy:
            check_editorial_title(title)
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
        # Visuals were grounded in their original segment. Retain them only in the
        # selected subsection, then check anchor uniqueness in the new group.
        candidates = []
        for _, text, source, _ in members:
            for visual in source.get("visuals", []):
                if (visual.get("anchor") in text and visual not in candidates):
                    candidates.append(visual)
        # Captions grounded in note text must still be in the final displayed
        # chapter, not a discarded or separately grouped subsection.
        visuals = []
        for visual in candidates:
            if ((visual.get("kind") == "drawing" or len(visuals) < 2) and
                    chapters[-1]["markdown"].count(visual["anchor"]) == 1 and
                    not any(v["anchor"] == visual["anchor"] for v in visuals) and
                    note_visual_evidence_present(visual, passages)):
                visuals.append(visual)
        if visuals:
            chapters[-1]["visuals"] = visuals
    return plan, chapters
