"""详尽正文按实际回看范围取原文，保留跨范围章节的证据归属。"""
from .model_input import compact_timed_records, timed_source_text
from .prompts import CHAPTER_CITATIONS, CHAPTER_CONTEXT, CHAPTER_MATERIAL, EXTRACT_MATERIAL, VIDEO_INSTRUCTIONS
from .segments import preceding_context


RANGE_MATERIAL = """material_ranges 是本章可读取的处理段。按核心问题筛选相关原文和同期画面。
其他章节也可读取相同处理段；间隔中的无关讨论必须跳过。context 仅作前文，不作为可选范围。"""
RANGE_CONTEXT = """用实际使用的材料确定回看范围。在 chapter 标记后另起一行写
<!-- ranges:[{"segment_ref":"P01","first":1.25,"last":3.5}] -->
每个回看入口应覆盖可独立观看的一段完整问答、论证、步骤演示或事件经过，保留理解它所需的铺垫与收束。
零散引语或一句相关的话可用于补充正文或存疑定位，不单设回看入口；同一完整讨论中的短暂插话无需拆开。
只有另一处形成了可独立观看的完整片段才另列范围。不要把两处之间的无关讨论并入同一范围。
first 和 last 分别复制同一处理段首条和末条相关原文的起始秒，包含两端。完整片段恰好只有一条材料时两值可相等。
facts 使用其 first、last 定位，合并相邻 facts 时须覆盖范围内的原文。独立的非连续片段分开列出，每章至少一个范围。"""
ISSUE_TIME = """存疑只摘取连续原文，用 source_seconds 指出该条原文的起始秒。已有 issues 的短编号可沿用。"""
GLOBAL_CHAPTER_INSTRUCTION = (VIDEO_INSTRUCTIONS["chapters"]
    .replace(CHAPTER_MATERIAL, RANGE_MATERIAL)
    .replace(CHAPTER_CONTEXT, RANGE_CONTEXT)
    .replace("<!-- summary:本章核心内容、重要结论及必要前提 -->", "")
    .replace(CHAPTER_CITATIONS, ISSUE_TIME)
    .replace('"evidence_ids":["New_S1"]', '"source_seconds":1.25'))
GLOBAL_EXTRACT_INSTRUCTION = VIDEO_INSTRUCTIONS["extract"].replace(EXTRACT_MATERIAL, RANGE_MATERIAL).replace(
    "每项fact只含text", "每项 fact 给出 text、first、last，后两项复制本条内容涉及的首末原文起始秒。"
    "提取时保留可独立观看的论证、问答或操作的上下文，区分完整片段与零散佐证。处理已有 facts 时沿用其真实边界，范围不能跨过未提取的原文；中间有无关讨论须拆成不同 facts。局部整理的预提取只需 text"
).replace("evidence_ids绑定来源", ISSUE_TIME)


def build_final_chapters(plan, segments, evidence, clipped_lines=None):
    material = {}
    for segment in segments:
        start, end = segment["start_seconds"], segment["end_seconds"]
        ref = segment["ref"]
        primary = compact_timed_records(evidence[segment["left"]:segment["right"]], clipped_lines or {})
        material[ref] = {"range_id": ref, "start_seconds": start, "end_seconds": end,
                         "primary": primary, "source_ids": [e["id"] for e in primary],
                         "context": preceding_context(evidence, start)}
    chapters = []
    for chapter in plan:
        ranges = sorted((material[ref] for ref in chapter["source_segment_refs"]), key=lambda r: r["start_seconds"])
        chapters.append({**chapter, "material_ranges": ranges, "primary": [e for r in ranges for e in r["primary"]],
                         "context": list({e["id"]: e for r in ranges for e in r["context"]}.values())})
    return chapters


def pack_global_chapter(chapter):
    packed = {key: chapter[key] for key in ("chapter_id", "title", "core_question", "topics", "issues") if key in chapter}
    packed["material_ranges"] = []
    for interval in chapter["material_ranges"]:
        sent = {key: interval[key] for key in ("range_id", "start_seconds", "end_seconds")}
        if "facts" in interval:
            sent["facts"] = [{k: v for k, v in fact.items() if k != "evidence_ids"} for fact in interval["facts"]]
        else:
            sent["primary"] = timed_source_text(interval["primary"])
        sent["context"] = timed_source_text(interval["context"])
        packed["material_ranges"].append(sent)
    return packed


def interval_sources(interval, first, last):
    """首末须来自当前材料，提取后的范围仍须覆盖其中连续的原文。"""
    if "facts" in interval:
        rows = [(f["first"], f["last"], f["evidence_ids"]) for f in interval["facts"]]
    else:
        rows = [(e["start_seconds"], e["start_seconds"], [e["id"]]) for e in interval["primary"]]
    selected = [(a, b, ids) for a, b, ids in rows if first <= a <= b <= last]
    if not selected or min(a for a, _, _ in selected) != first or max(b for _, b, _ in selected) != last:
        raise ValueError("范围须使用当前处理段材料中可见的首末起始秒")
    sources = dict.fromkeys(i for _, _, ids in selected for i in ids)
    if "facts" in interval:
        positions = [index for index, identifier in enumerate(interval["source_ids"]) if identifier in sources]
        if positions[-1] - positions[0] + 1 != len(positions):
            raise ValueError("范围跨过未提取的原文，请沿用连续 facts 的首末起始秒")
    return list(sources)


def extract_fact_sources(interval, value):
    return {"range_id": interval["range_id"], "issues": value["issues"],
            "facts": [{**f, "evidence_ids": interval_sources(interval, f["first"], f["last"])} for f in value["facts"]]}


def resolve_chapter(chapter, spans):
    intervals = {r["range_id"]: r for r in chapter["material_ranges"]}
    material, times = [], []
    for span in spans:
        interval = intervals[span["segment_ref"]]
        records = [e for e in interval["primary"] if span["first"] <= e["start_seconds"] <= span["last"]]
        end = max(e["end_seconds"] for e in records)
        # 跨越后续无关材料的长字幕或画面在下一条原文起点截住。
        following = next((e["start_seconds"] for e in interval["primary"] if e["start_seconds"] > span["last"]), interval["end_seconds"])
        end = min(end, following)
        basis = "speech" if any(e["kind"] == "speech" for e in records) else "frame"
        times.append({"start_seconds": span["first"], "end_seconds": end, "timestamp_basis": basis})
        material.extend(records)
    merged = []
    for span in sorted(times, key=lambda r: r["start_seconds"]):
        if merged and span["start_seconds"] <= merged[-1]["end_seconds"]:
            merged[-1]["end_seconds"] = max(merged[-1]["end_seconds"], span["end_seconds"])
            if span["timestamp_basis"] == "speech":
                merged[-1]["timestamp_basis"] = "speech"
        else:
            merged.append(span.copy())
    primary = list({e["id"]: e for e in material}.values())
    return {**chapter, "time_ranges": merged, "primary": primary, "context": [], "material_ranges": []}
