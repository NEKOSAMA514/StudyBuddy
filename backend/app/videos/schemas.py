"""视频大纲、结果版本与时间戳依据校验。"""
from bisect import bisect_left, bisect_right
import math
from pydantic import Field, field_validator
from ..errors import AppError
from ..analysis.schemas import Record, ChapterPlan, Extracted, ChapterBatch, Overview, QuoteRepairs
from ..analysis.content_types import CONTENT_TYPES, complete_content_type
from ..analysis.schemas import ConciseNote
from .model_input import find_source_quote
from .segments import CONTEXT_SECONDS

FORMAT_VERSION = 4


class VideoChapterPlan(ChapterPlan):
    start_anchor_id: str | None = None


class Outline(Record):
    chapters: list[VideoChapterPlan] = Field(min_length=1)
    video_summary: str = Field(min_length=1)
    content_type: str = Field(json_schema_extra={"enum": list(CONTENT_TYPES.values())})

    @field_validator("content_type")
    @classmethod
    def complete_content_type(cls, value):
        return complete_content_type(value)

SCHEMAS = {"outline": Outline, "extract": Extracted, "chapters": ChapterBatch, "overview": Overview, "issue_quotes": QuoteRepairs, "concise": ConciseNote}


def validate_evidence_timestamps(ids, evidence, duration):
    if not ids or any(i not in evidence for i in ids):
        raise AppError("invalid_evidence", "笔记引用了不存在的证据。")
    for identifier in ids:
        item = evidence[identifier]
        if not (math.isfinite(item["start_seconds"]) and math.isfinite(item["end_seconds"])
                and 0 <= item["start_seconds"] <= item["end_seconds"] <= duration):
            raise AppError("invalid_timestamp", "原始证据时间范围无效。")


def ground_timestamps(ids, evidence, duration):
    validate_evidence_timestamps(ids, evidence, duration)
    basis = "speech" if any(evidence[i]["kind"] == "speech" for i in ids) else "frame"
    anchors = [evidence[i] for i in ids if evidence[i]["kind"] == basis]
    return {"start_seconds": min((item["start_seconds"] for item in anchors), default=None),
            "end_seconds": max((item["end_seconds"] for item in anchors), default=None),
            "timestamp_basis": basis if anchors else None}


def current_notes(result):
    return bool(result and result.get("format_version") in {4, 5} and result.get("chapters"))


def ground_chapters(chapters, issues, evidence, duration, *, start=0.0, end=None, legacy_ocr_line_join=False):
    end = duration if end is None else end
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= duration):
        raise AppError("invalid_timestamp", "笔记覆盖范围无效。")
    result, seen = [], set()
    previous = start
    for chapter in chapters:
        if chapter["chapter_id"] in seen:
            raise AppError("invalid_evidence", "笔记章节编号重复。")
        seen.add(chapter["chapter_id"])
        location = ground_timestamps(chapter["evidence_ids"], evidence, duration)
        left, right = chapter["start_seconds"], chapter["end_seconds"]
        if not (math.isfinite(left) and math.isfinite(right) and left == previous < right <= end):
            raise AppError("invalid_timestamp", "章节时间范围不连续或无效。")
        previous = right
        result.append({**chapter, "timestamp_basis": location["timestamp_basis"]})
    if previous != end:
        raise AppError("invalid_timestamp", "章节没有覆盖已完成范围的末尾。")
    for issue in issues:
        ground_timestamps(issue["evidence_ids"], evidence, duration)
        if issue["chapter_id"] not in seen or issue.get("quote") and find_source_quote(
                issue["quote"], (evidence[i] for i in issue["evidence_ids"]), legacy_ocr_line_join=legacy_ocr_line_join) is None:
            raise AppError("invalid_evidence", "存疑原文与对应证据不一致。")
    return result


def ground_detailed_result(result, evidence, duration, complete):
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
        ranges = []
        for item in sorted(sources, key=lambda source: (source["start_seconds"], source["end_seconds"])):
            left = item["start_seconds"]
            right = min(item["end_seconds"], primary_ends.get((issue["chapter_id"], item["id"]), duration))
            basis = "speech" if item["kind"] == "speech" else "frame"
            if ranges and left <= ranges[-1]["end_seconds"]:
                ranges[-1]["end_seconds"] = max(right, ranges[-1]["end_seconds"])
                if basis == "speech":
                    ranges[-1]["timestamp_basis"] = basis
            else:
                ranges.append({"start_seconds": left, "end_seconds": right, "timestamp_basis": basis})
        issues.append({**issue, "time_ranges": ranges})
    return grounded, issues
