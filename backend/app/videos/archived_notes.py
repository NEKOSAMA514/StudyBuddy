"""保留归档全局详尽笔记的证据与回看校验。"""
from bisect import bisect_left, bisect_right
from ..errors import AppError
from .model_input import find_source_quote
from .schemas import source_time_ranges, validate_evidence_timestamps
from .segments import CONTEXT_SECONDS


def ground_archived_notes(result, evidence, duration, complete):
    selective = result.get("range_selection") == "chapter"
    stop_at = bisect_right if selective else bisect_left
    starts = {e["start_seconds"] for e in evidence.values()} if selective else set()
    chapters = result["chapters"]
    primary_ids, chapter_ranges, primary_ends = set(), [], {}
    grounded = []
    issue_locations = {}
    for number, chapter in enumerate(chapters, 1):
        ids = chapter["evidence_ids"]
        validate_evidence_timestamps(ids, evidence, duration)
        if chapter["chapter_id"] != f"C{number}" or len(set(ids)) != len(ids) or (not selective and primary_ids.intersection(ids)):
            raise AppError("invalid_evidence", "笔记章节编号或主依据重复。")
        ordered = sorted(ids, key=lambda i: evidence[i]["start_seconds"])
        times = [evidence[i]["start_seconds"] for i in ordered]
        used = 0
        primary_ids.update(ids)
        previous = 0
        ranges = []
        if not chapter.get("time_ranges"):
            raise AppError("invalid_timestamp", "笔记章节没有回看范围。")
        for interval in chapter["time_ranges"]:
            left, right = interval.get("start_seconds"), interval.get("end_seconds")
            if (not isinstance(left, (int, float)) or not isinstance(right, (int, float))
                    or not previous <= left <= right <= duration or (not selective and left == right)
                    or interval.get("timestamp_basis") not in {"speech", "frame"}):
                raise AppError("invalid_timestamp", "笔记章节回看范围无效。")
            first, stop = bisect_left(times, left), stop_at(times, right)
            if first != used or stop == first:
                raise AppError("invalid_evidence", "章节主依据与回看范围不一致。")
            members = ordered[first:stop]
            if selective:
                material_end = max(evidence[i]["end_seconds"] for i in members)
                if left != times[first] or right > material_end or (right < material_end and right not in starts and right != duration):
                    raise AppError("invalid_timestamp", "回看范围必须使用实际材料的时间边界。")
            basis = "speech" if any(evidence[i]["kind"] == "speech" for i in members) else "frame"
            if interval["timestamp_basis"] != basis:
                raise AppError("invalid_evidence", "回看范围的定位依据不一致。")
            if ranges and previous == left:
                ranges[-1]["end_seconds"] = right
                if basis == "speech":
                    ranges[-1]["timestamp_basis"] = basis
            else:
                ranges.append(dict(interval))
            used = stop
            chapter_ranges.append((left, right))
            previous = right
        if used != len(ids):
            raise AppError("invalid_evidence", "章节主依据落在回看范围之外。")
        for span in ranges:
            first, stop = bisect_left(times, span["start_seconds"]), stop_at(times, span["end_seconds"])
            primary_ends.update(((chapter["chapter_id"], i), span["end_seconds"]) for i in ordered[first:stop])
        grounded.append({**chapter, "time_ranges": ranges})
        issue_locations[chapter["chapter_id"]] = (set(ids), [span["start_seconds"] for span in ranges])
    previous = 0
    if not selective:
        for left, right in sorted(chapter_ranges):
            if left < previous or complete and left != previous:
                raise AppError("invalid_timestamp", "笔记章节回看范围重叠或覆盖不完整。")
            previous = right
        if complete and previous != duration:
            raise AppError("invalid_timestamp", "笔记章节没有覆盖视频末尾。")
    if primary_ids != set(result["evidence_ids"]):
        raise AppError("invalid_evidence", "笔记主依据与章节不一致。")

    issues = []
    for issue in result["source_issues"]:
        ids = issue["evidence_ids"]
        validate_evidence_timestamps(ids, evidence, duration)
        sources = [evidence[i] for i in ids]
        if issue["chapter_id"] not in issue_locations:
            raise AppError("invalid_evidence", "存疑引用了不存在的章节。")
        owned, chapter_starts = issue_locations[issue["chapter_id"]]
        citable = bool(owned.intersection(ids))
        for source in sources:
            if selective or source["id"] in owned:
                continue
            left, right = source["start_seconds"], source["end_seconds"]
            if not any(left < start and (left >= start - CONTEXT_SECONDS or right > start - CONTEXT_SECONDS)
                       for start in chapter_starts):
                raise AppError("invalid_evidence", "存疑引用超出本章材料与前文范围。")
            if source["kind"] == "frame" and any(left < start <= right for start in chapter_starts):
                citable = True
        if (not selective and not citable) or issue.get("quote") and find_source_quote(issue["quote"], sources) is None:
            raise AppError("invalid_evidence", "存疑原文与对应证据不一致。")
        ranges = source_time_ranges(
            {**item, "end_seconds": min(item["end_seconds"], primary_ends.get((issue["chapter_id"], item["id"]), duration))}
            for item in sources)
        issues.append({**issue, "time_ranges": ranges})
    return grounded, issues
