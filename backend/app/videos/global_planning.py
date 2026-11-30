"""详尽视频的分段整理和全局章节规划协议。"""
import re
from typing import Annotated

from pydantic import Field, field_validator

from ..analysis.content_types import CONTENT_TYPES, complete_content_type
from ..analysis.schemas import Extracted, Fact, Record
from .global_material import GLOBAL_CHAPTER_INSTRUCTION, GLOBAL_EXTRACT_INSTRUCTION
from .prompts import SYSTEM_SUMMARY_PROMPT, VIDEO_INSTRUCTIONS
from .schemas import SCHEMAS


class SegmentSummary(Record):
    video_summary: str = Field(min_length=1)
    topic_suggestions: list[Annotated[str, Field(min_length=1)]]
    content_type_suggestions: list[Annotated[str, Field(json_schema_extra={"enum": list(CONTENT_TYPES)})]]

    @field_validator("content_type_suggestions")
    @classmethod
    def supported_types(cls, values):
        if any(value not in CONTENT_TYPES for value in values):
            raise ValueError("内容类型建议须使用给定的类型名称")
        return values


SEGMENT_INSTRUCTION = """整理当前处理段的 evidence，context 只提供上一段导览。合并重复的语音与画面信息，
用简洁的 video_summary 保留本段各独立问题、主要观点、理由、步骤和有价值的补充，忠实保留原文中明确的归属。
topic_suggestions 列出本段支持的视频主题建议。content_type_suggestions 从给定名称中选择可能的类型，
由后续全局规划判断全片主题和类型。只整理本段，不划章或输出时间边界。
可选类型：""" + "、".join(CONTENT_TYPES)


class SegmentChapter(Record):
    title: str = Field(min_length=1)
    core_question: str = Field(min_length=1)
    topics: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)
    source_segment_refs: list[str] = Field(min_length=1)


class SegmentGlobalOutline(Record):
    video_title: str = Field(min_length=1)
    content_type: str = Field(json_schema_extra={"enum": list(CONTENT_TYPES)})
    tags: list[Annotated[str, Field(min_length=1)]]
    overview: str = Field(min_length=1)
    chapters: list[SegmentChapter] = Field(min_length=1)

    @field_validator("content_type")
    @classmethod
    def normalize_type(cls, value):
        return complete_content_type(value)


SEGMENT_GLOBAL_INSTRUCTION = """综合 segments 的全部导览、主题和类型建议，确定整部视频的主题、主要内容类型和阅读顺序。
每个 ref 表示一个预算处理段。同一段可供多章读取，一章也可引用相隔较远的多段。按具体问题归组，收齐直接相关的主张、
论据和补充，区分独立问题和不同观点。问答保持题目边界，教程遵循步骤依赖。给出章节标题、核心问题、子主题和
source_segment_refs。每章应有能独立讲清问题的内容。零散引语可作相关章节的佐证，勿仅为一句话另立章节。
引用本章需要重读的所有处理段；精确回看时间由正文决定。第一段的类型仅是建议。
video_title 概括全片，tags 列代表主题，overview 用一个简短段落介绍主题、覆盖内容和组织关系，可简述主要结论。
不要展开案例、条件或细节，也不用逐章复述。"""


def validate_segment_plan(value, segments):
    plan = SegmentGlobalOutline.model_validate(value).model_dump()
    known = {segment["ref"] for segment in segments}
    for chapter in plan["chapters"]:
        refs = chapter["source_segment_refs"]
        if set(refs) - known or len(set(refs)) != len(refs):
            raise ValueError("每章的 source_segment_refs 只能引用已有处理段，同一章内不可重复")
    return plan


def segment_inputs(segments):
    rows = [{k: value for k, value in segment.items() if k not in {"left", "right"}} for segment in segments]
    yield {"segments": rows}
    # 只压缩相同表述，保留独有的问题和每段的出处。
    compact = []
    for row in rows:
        clauses = dict.fromkeys(s for s in re.split(r"(?<=[。！？；])", row["video_summary"]) if s)
        summary = "".join(clauses)
        topics = [t for t in dict.fromkeys(row["topic_suggestions"]) if t not in summary]
        compact.append({**row, "video_summary": summary, "topic_suggestions": topics,
                        "content_type_suggestions": list(dict.fromkeys(row["content_type_suggestions"]))})
    yield {"segments": compact}
    # 用前一处原文所在段的引用表示重复导览，所有不同导览均保留一次。
    first = {}
    concise = []
    for row in compact:
        summary = row["video_summary"]
        if summary in first:
            concise.append({**row, "video_summary": f"同 {first[summary]} 的导览"})
        else:
            first[summary] = row["ref"]
            concise.append(row)
    yield {"segments": concise}


class SourceRange(Record):
    segment_ref: str
    first: float = Field(ge=0, allow_inf_nan=False)
    last: float = Field(ge=0, allow_inf_nan=False)


class TimedDraft(Record):
    chapter_id: str = Field(min_length=1)
    markdown: str = Field(min_length=1)
    issues: list[dict] = Field(default_factory=list)
    source_ranges: list[SourceRange] = Field(min_length=1)


class TimedFact(Fact):
    first: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    last: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class TimedExtract(Extracted):
    facts: list[TimedFact]


def configure_global_model(model):
    model.system_prompt = SYSTEM_SUMMARY_PROMPT.replace("首次规划确定", "全局章节规划确定")
    model.schemas = {**SCHEMAS, "outline": SegmentSummary, "global_outline": SegmentGlobalOutline, "extract": TimedExtract}
    model.instructions = {**VIDEO_INSTRUCTIONS, "outline": SEGMENT_INSTRUCTION, "global_outline": SEGMENT_GLOBAL_INSTRUCTION,
                          "chapters": GLOBAL_CHAPTER_INSTRUCTION, "extract": GLOBAL_EXTRACT_INSTRUCTION}
