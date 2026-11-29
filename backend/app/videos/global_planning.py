"""详尽视频的局部语义单元和全局章节规划协议。"""
from collections import Counter
import re
from typing import Annotated

from pydantic import Field, field_validator

from ..analysis.content_types import CONTENT_TYPES, complete_content_type
from ..analysis.schemas import Record
from .global_material import GLOBAL_CHAPTER_INSTRUCTION, GLOBAL_EXTRACT_INSTRUCTION
from .prompts import VIDEO_INSTRUCTIONS
from .schemas import SCHEMAS


class LocalItem(Record):
    start_seconds: float
    topic: str = Field(min_length=1)
    summary: str = Field(min_length=1)


class LocalOutline(Record):
    video_summary: str = Field(min_length=1)
    content_type: str = Field(json_schema_extra={"enum": list(CONTENT_TYPES.values())})
    local_items: list[LocalItem] = Field(min_length=1)

    @field_validator("content_type")
    @classmethod
    def normalize_type(cls, value):
        return complete_content_type(value)


LOCAL_INSTRUCTION = """按时间整理当前片段连续讨论的资料单元，返回 local_items、video_summary 和 content_type。
每个单元的 start_seconds 原样复制本段一行材料的起始秒，首项使用第一行的起始秒，之后严格递增。
合并同一问题的连续解释、论据与案例；独立问题分开，话题中断后重现另起单元。
topic 写具体问题；summary 简要保留观点、不同回答者、理由、例子及步骤依赖。重复介绍简写，有增量的信息要保留。
context 是上一段导览，只整理 evidence 中的材料。已有 content_type 原样沿用，首次从下列类型选取完整文字：\n""" + "\n".join(CONTENT_TYPES.values())


class PlannedChapter(Record):
    title: str = Field(min_length=1)
    core_question: str = Field(min_length=1)
    topics: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)
    local_item_ids: list[str] = Field(min_length=1)


class GlobalOutline(Record):
    chapters: list[PlannedChapter] = Field(min_length=1)


GLOBAL_INSTRUCTION = """一次规划整部视频最终笔记的阅读顺序。index 中每行 L 编号是一段连续讨论。
先阅读全文，再为每章写一个能独立回答的核心问题。段导览仅供理解背景。对每个问题回查整份 index，收齐提问、各方回答、解释和点评。
讨论和评论中，前段提出的现象与后段对同一现象给出的原因、机制、反例或后果应归入同一论证章，两处之间的其他问题留在各自章节。一个单元同时回顾上文并引出新话题时，按它对哪个问题提供了更直接的论据决定归属。
逐章核对每个单元是否直接回答本章核心问题。相邻的几段若分别回应不同质疑、依赖不同证据或推导不同结论，应各自成章。避免用“围绕某人/某作品的争议”等笼统问题捆绑多项反驳。引文、插叙或补充例子按实际用途归属。
完成归组后再排阅读顺序。教程遵循操作依赖，问答保留每题独立边界和不同回答者的观点，论证可以先给出主张再呈现各处支撑材料。只有具体问题和论据确有联系时才跨段归并。
每章给出 title、core_question、topics 和 local_item_ids。每个输入编号必须恰好出现一次，不生成章号或时间。"""


def validate_global_plan(value, expected):
    plan = GlobalOutline.model_validate(value).model_dump()
    found = Counter(i for chapter in plan["chapters"] for i in chapter["local_item_ids"])
    required = set(expected)
    if set(found) != required or any(n != 1 for n in found.values()):
        raise ValueError(f"local_item_ids 漏号 {sorted(required-found.keys())}，未知 {sorted(found.keys()-required)}，"
                         f"重复 {[i for i, n in found.items() if n > 1]}")
    return plan


def global_inputs(guides, items):
    def payload(rows, summaries=None):
        result = {"index": "\n".join(f"{item['id']} | {row}" for item, row in zip(items, rows))}
        if summaries:
            result["segment_guides"] = summaries
        return result

    def short(text, limit):
        # 保留完整语意分句；无自然分界时保留原句。
        parts = re.split(r"(?<=[。！？；，、])", text)
        result = parts[0]
        for part in parts[1:]:
            if len(result) + len(part) > limit:
                break
            result += part
        return result

    full = [f"{i['topic']} | {i['summary']}" for i in items]
    yield payload(full, guides)
    yield payload(full)
    for limit in (160, 80, 40):
        rows = [f"{short(i['topic'], limit)} | {short(i['summary'].removeprefix(i['topic']).lstrip('：， '), limit)}"
                for i in items]
        variants = {}
        for row, original in zip(rows, full):
            variants.setdefault(row, set()).add(original)
        yield payload([row if len(variants[row]) == 1 else original for row, original in zip(rows, full)])


def configure_global_model(model):
    model.schemas = {**SCHEMAS, "outline": LocalOutline, "global_outline": GlobalOutline}
    model.instructions = {**VIDEO_INSTRUCTIONS, "outline": LOCAL_INSTRUCTION, "global_outline": GLOBAL_INSTRUCTION,
                          "chapters": GLOBAL_CHAPTER_INSTRUCTION, "extract": GLOBAL_EXTRACT_INSTRUCTION,
                          "overview": GLOBAL_OVERVIEW_INSTRUCTION}


GLOBAL_OVERVIEW_INSTRUCTION = """依据按阅读顺序排列的 chapter_summaries 生成 title、tags 和 overview_paragraphs。
从每章的标题、核心问题和正文摘要中提炼全片结论，说明最重要的跨章关系及其依据。长片分批汇总时沿用输入摘要的顺序。
沿用已确定的 content_type。概览写一至两段，避免逐章复述或添加材料之外的点评。标题概括主题，标签有代表性且不重复。"""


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
source_segment_refs。引用本章需要重读的所有处理段；精确回看时间由正文决定。第一段的类型仅是建议。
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
