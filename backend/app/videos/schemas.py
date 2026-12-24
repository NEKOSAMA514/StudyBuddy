"""视频大纲、结果版本与时间戳依据校验。"""
import math
from bisect import bisect_left, bisect_right
from typing import Annotated, Literal
from pydantic import Field, field_validator
from .prompts import VIDEO_STYLES
from ..errors import AppError
from ..analysis.schemas import Record, Extracted, ChapterBatch, Overview, QuoteRepairs
from ..analysis.schemas import ConciseNote, VisualSuggestions, VisualReviews
from .model_input import find_source_quote

LEGACY_FORMAT_VERSION = 4
ARCHIVED_FORMAT_VERSION = 5
FORMAT_VERSION = 6


class VideoChapterPlan(Record):
    title: str = Field(min_length=1)
    core_question: str = Field(min_length=1)
    writing_mode: Literal["知识讲解", "案例归纳", "多对象比较", "叙事与展示", "事件分析", "操作过程", "综合复盘"]
    topics: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)
    start_anchor_ids: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)


class Outline(Record):
    content_type: str = Field(json_schema_extra={"enum": list(VIDEO_STYLES)})
    chapters: list[VideoChapterPlan] = Field(min_length=1)
    video_summary: str = Field(min_length=1)
    writing_strategy: str = Field(min_length=1)

    @field_validator("content_type")
    @classmethod
    def supported_type(cls, value):
        if value not in VIDEO_STYLES:
            raise ValueError("unsupported_video_content_type")
        return value


class ConciseGroup(Record):
    title: str = Field(min_length=1)
    sections: list[str] = Field(min_length=1)


class ConciseArrangement(Record):
    title: str = Field(min_length=1)
    groups: list[ConciseGroup] = Field(min_length=1)
    omitted: list[str] = Field(default_factory=list)


SCHEMAS = {"concise_arrange": ConciseArrangement, "outline": Outline, "extract": Extracted, "chapters": ChapterBatch, "overview": Overview, "issue_quotes": QuoteRepairs, "concise": ConciseNote, "visuals": VisualSuggestions, "visuals_verify": VisualReviews}


def validate_evidence_timestamps(ids, evidence, duration):
    if not ids or any(i not in evidence for i in ids):
        raise AppError("invalid_evidence", "笔记引用了不存在的证据。")
    for identifier in ids:
        item = evidence[identifier]
        left, right = item["start_seconds"], item["end_seconds"]
        if type(left) not in (int, float) or type(right) not in (int, float) or not 0 <= left <= right <= duration:
            raise AppError("invalid_timestamp", "原始证据时间范围无效。")


def ground_timestamps(ids, evidence, duration):
    validate_evidence_timestamps(ids, evidence, duration)
    basis = "speech" if any(evidence[i]["kind"] == "speech" for i in ids) else "frame"
    anchors = [evidence[i] for i in ids if evidence[i]["kind"] == basis]
    return {"start_seconds": min((item["start_seconds"] for item in anchors), default=None),
            "end_seconds": max((item["end_seconds"] for item in anchors), default=None),
            "timestamp_basis": basis if anchors else None}


def source_time_ranges(sources):
    ranges = []
    for source in sorted(sources, key=lambda item: item["start_seconds"]):
        left, right = source["start_seconds"], source["end_seconds"]
        basis = "speech" if source["kind"] == "speech" else "frame"
        if ranges and left <= ranges[-1]["end_seconds"]:
            ranges[-1]["end_seconds"] = max(right, ranges[-1]["end_seconds"])
            if basis == "speech":
                ranges[-1]["timestamp_basis"] = basis
        else:
            ranges.append({"start_seconds": left, "end_seconds": right, "timestamp_basis": basis})
    return ranges


def current_notes(result):
    if not result or not result.get("chapters"):
        return False
    version = result.get("format_version")
    return version == LEGACY_FORMAT_VERSION or (
        version in {ARCHIVED_FORMAT_VERSION, FORMAT_VERSION} and result.get("note_style", "detailed") == "detailed"
    )


def ground_chapters(chapters, issues, evidence, duration, *, start=0.0, end=None,
                    legacy_ocr_line_join=False, format_version=LEGACY_FORMAT_VERSION, primary_ids=None, issue_scopes=None):
    end = duration if end is None else end
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= duration):
        raise AppError("invalid_timestamp", "笔记覆盖范围无效。")
    if format_version == FORMAT_VERSION:
        result = _ground_time_ranges(chapters, evidence, duration, start, end, primary_ids)
    elif format_version == LEGACY_FORMAT_VERSION:
        result = _ground_legacy_chapters(chapters, evidence, duration, start, end)
    else:
        raise AppError("invalid_evidence", "无法校验当前笔记格式。")
    seen = {chapter["chapter_id"] for chapter in result}
    for issue in issues:
        ids = issue["evidence_ids"]
        ground_timestamps(ids, evidence, duration)
        if issue_scopes is not None:
            allowed, citable = issue_scopes.get(issue["chapter_id"], (set(), set()))
            if not allowed.issuperset(ids) or not citable.intersection(ids):
                raise AppError("invalid_evidence", "存疑项引用的证据不属于对应章节材料。")
        if issue["chapter_id"] not in seen or issue.get("quote") and find_source_quote(
                issue["quote"], (evidence[i] for i in ids), legacy_ocr_line_join=legacy_ocr_line_join) is None:
            raise AppError("invalid_evidence", "存疑原文与对应证据不一致。")
    return result


def _ground_legacy_chapters(chapters, evidence, duration, start, end):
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
    return result


def _ground_time_ranges(chapters, evidence, duration, start, end, primary_ids):
    result, chapter_ids, owned, intervals = [], set(), set(), []
    owned_times = set()
    for chapter in chapters:
        identifier, ids = chapter["chapter_id"], chapter["evidence_ids"]
        if identifier in chapter_ids or len(ids) != len(set(ids)) or owned.intersection(ids):
            raise AppError("invalid_evidence", "笔记章节编号或主依据重复。")
        chapter_ids.add(identifier)
        owned.update(ids)
        location = ground_timestamps(ids, evidence, duration)
        times = sorted(evidence[i]["start_seconds"] for i in ids)
        if owned_times.intersection(times):
            raise AppError("invalid_evidence", "同一时刻的主依据属于不同章节。")
        owned_times.update(times)
        ranges = chapter.get("time_ranges")
        if not isinstance(ranges, list) or not ranges or {"start_seconds", "end_seconds"}.intersection(chapter):
            raise AppError("invalid_timestamp", "章节回看范围格式无效。")
        previous, used = start, 0
        for interval in ranges:
            if not isinstance(interval, dict) or set(interval) != {"start_seconds", "end_seconds"}:
                raise AppError("invalid_timestamp", "章节回看范围格式无效。")
            left, right = interval["start_seconds"], interval["end_seconds"]
            if (type(left) not in (int, float) or type(right) not in (int, float) or
                    not previous <= left <= right <= end or left == right != duration):
                raise AppError("invalid_timestamp", "章节回看范围无效或顺序错误。")
            first = bisect_left(times, left, lo=used)
            stop = (bisect_right if right == duration else bisect_left)(times, right, lo=first)
            if first != used or first == stop or times[first] != left:
                raise AppError("invalid_evidence", "章节回看范围必须从对应主依据的实际时间开始。")
            intervals.append((left, right))
            previous, used = right, stop
        if used != len(ids):
            raise AppError("invalid_evidence", "章节主依据落在回看范围之外。")
        result.append({**chapter, "timestamp_basis": location["timestamp_basis"]})
    if primary_ids is not None and (len(primary_ids) != len(owned) or set(primary_ids) != owned):
        raise AppError("invalid_evidence", "笔记章节未完整覆盖主要材料。")
    # 保存结果按实际范围核对重叠。分段生成或恢复时另核对全部清洗材料及段末。
    ordered = sorted(intervals)
    for previous, following in zip(ordered, ordered[1:]):
        if previous[1] > following[0] or primary_ids is not None and previous[1] != following[0]:
            raise AppError("invalid_timestamp", "章节回看范围重叠或覆盖不连续。")
    if not ordered or primary_ids is not None and ordered[-1][1] != end:
        raise AppError("invalid_timestamp", "章节没有覆盖已完成范围的末尾。")
    return result
