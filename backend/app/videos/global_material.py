"""详尽正文按实际回看范围取原文，保留跨范围章节的证据归属。"""
from .model_input import pack_timed_evidence, split_chapter_context
from .prompts import CHAPTER_CITATIONS, CHAPTER_CONTEXT, CHAPTER_MATERIAL, EXTRACT_MATERIAL, VIDEO_INSTRUCTIONS
from .segments import preceding_context


RANGE_MATERIAL = """material_ranges按原片顺序列出本章负责的各个回看范围，可能相隔甚远。每个范围的primary有证据编号、真实起止秒、来源类型及已有说话人；同一范围的facts由该范围原文提取。用时间关联画面与语音，保留不同说话人的归属。"""
RANGE_CONTEXT = """每个范围的context取该范围开始前一分钟，只辅助理解和衔接。primary开头可能包含范围开始时仍可见的画面。只将本章各范围的新增内容写入正文，不补写间隔里的材料。"""
GLOBAL_CHAPTER_INSTRUCTION = (VIDEO_INSTRUCTIONS["chapters"]
    .replace(CHAPTER_MATERIAL, RANGE_MATERIAL)
    .replace(CHAPTER_CONTEXT, RANGE_CONTEXT)
    .replace(CHAPTER_CITATIONS, "证据编号只用于存疑项。evidence_ids填本章primary内真实的E编号或已有issues的证据编号。facts不是连续原文。")
    .replace('"New_S1"', '"E1"'))
GLOBAL_EXTRACT_INSTRUCTION = VIDEO_INSTRUCTIONS["extract"].replace(
    EXTRACT_MATERIAL, RANGE_MATERIAL + "\n" + RANGE_CONTEXT + """
如有video_summary，用它理解主线与重点，不作为事实依据。material_ranges只含一条范围，从该范围primary或facts中提取。
若没有material_ranges，则是局部整理的超长材料预提取，读取顶层primary或facts。存疑项只引用实际原文的E编号；已有facts可以进一步压缩，不将其当作连续原文。""")


def build_final_chapters(plan, items, all_evidence, original):
    local = {item["id"]: item for item in items}
    primary_by_id = {original[item["id"]]["id"]: item for item in all_evidence}
    chapters = []
    for chapter in plan:
        ranges = []
        for unit in sorted((local[identifier] for identifier in chapter["local_item_ids"]),
                           key=lambda item: item["start_seconds"]):
            start, end = unit["start_seconds"], unit["end_seconds"]
            primary = [primary_by_id[identifier] for identifier in unit["evidence_ids"]]
            if ranges and ranges[-1]["end_seconds"] == start:
                ranges[-1]["end_seconds"] = end
                ranges[-1]["primary"].extend(primary)
            else:
                ranges.append({"range_id": f"R{len(ranges) + 1}", "start_seconds": start, "end_seconds": end,
                               "primary": primary, "context": preceding_context(all_evidence, start)})
        time_ranges = [{"start_seconds": interval["start_seconds"], "end_seconds": interval["end_seconds"],
                        "timestamp_basis": "speech" if any(item["kind"] == "speech" for item in interval["primary"])
                        else "frame"} for interval in ranges]
        primary = [item for interval in ranges for item in interval["primary"]]
        context = {item["id"]: item for interval in ranges for item in interval["context"]}
        chapters.append({**chapter, "time_ranges": time_ranges, "material_ranges": ranges,
                         "primary": primary, "context": list(context.values())})
    return chapters


def pack_global_chapter(chapter):
    packed = {key: chapter[key] for key in ("chapter_id", "title", "core_question", "topics", "issues") if key in chapter}
    packed["material_ranges"] = []
    clipped_lines = chapter.get("clipped_lines", {})
    for interval in chapter["material_ranges"]:
        sent = {key: interval[key] for key in ("range_id", "start_seconds", "end_seconds")}
        seen_frames = set()
        if "facts" in interval:
            sent["facts"] = interval["facts"]
            preceding = interval["context"]
        else:
            crossing, preceding = split_chapter_context(interval)
            sent["primary"] = pack_timed_evidence([*crossing, *interval["primary"]], seen_frames, clipped_lines, cite=True)
        sent["context"] = pack_timed_evidence(preceding, seen_frames, clipped_lines)
        packed["material_ranges"].append(sent)
    return packed


def extract_fact_sources(interval, value):
    if "facts" in interval:
        ids = list(dict.fromkeys(identifier for fact in interval["facts"] for identifier in fact["evidence_ids"]))
    else:
        crossing, _ = split_chapter_context(interval)
        ids = list(dict.fromkeys(item["id"] for item in [*crossing, *interval["primary"]]))
    allowed = set(ids)
    issues = [issue for issue in value["issues"]
              if (identifiers := issue.get("evidence_ids")) and isinstance(identifiers, list)
              and all(isinstance(identifier, str) and identifier in allowed for identifier in identifiers)]
    return {"range_id": interval["range_id"], "issues": issues,
            "facts": [{**fact, "evidence_ids": ids} for fact in value["facts"]]}
