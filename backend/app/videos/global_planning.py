"""详尽视频的局部语义单元和全局章节规划协议。"""
from pydantic import Field, field_validator

from ..analysis.content_types import CONTENT_TYPES, complete_content_type
from ..analysis.schemas import Record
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


def configure_global_model(model):
    model.schemas = {**SCHEMAS, "outline": LocalOutline}
    model.instructions = {**VIDEO_INSTRUCTIONS, "outline": LOCAL_INSTRUCTION}
