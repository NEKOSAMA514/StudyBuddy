"""详尽视频的预算分段、资料整理与原文定位。"""
from dataclasses import replace
from typing import Annotated
from pydantic import Field, field_validator

from ..analysis.content_types import CONTENT_TYPES
from ..analysis.schemas import Record
from ..errors import AppError
from ..util.json_io import atomic_json
from .detailed import DetailedVideoGeneration
from .global_planning import SEGMENT_GLOBAL_INSTRUCTION, SegmentGlobalOutline, segment_inputs, validate_segment_plan
from .model_input import timed_source_characters
from .segments import SegmentPlan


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


class SegmentPlanning(DetailedVideoGeneration):
    checkpoint_version = 5

    def __init__(self, *args, global_input_limit=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.global_input_limit = global_input_limit
        self.model.schemas = {**self.model.schemas, "outline": SegmentSummary, "global_outline": SegmentGlobalOutline}
        self.model.instructions = {**self.model.instructions, "outline": SEGMENT_INSTRUCTION,
                                   "global_outline": SEGMENT_GLOBAL_INSTRUCTION}

    def validate(self, operation, payload, value):
        if operation == "global_outline":
            return validate_segment_plan(value, payload["segments"])
        if operation == "outline":
            return SegmentSummary.model_validate(value).model_dump()
        return super().validate(operation, payload, value)

    async def local_outline(self, primary, previous):
        payload = {"timed_sources": True, "evidence": primary, "context": previous}
        extracted = set()
        while not self.fits("outline", payload):
            # 同一时刻不能再切段。按来源分别压缩，保留各自的时间、来源类型和原文映射。
            if primary[0]["start_seconds"] != primary[-1]["start_seconds"]:
                raise AppError("model_input_budget", "局部整理材料超过输入上限，请提高输入预算。")
            evidence = payload["evidence"]
            index = max(range(len(evidence)), key=lambda i: len(evidence[i]["text"]))
            source = evidence[index]
            field = "facts" if source["id"] in extracted else "primary"

            def make(records):
                interval = {"range_id": source["id"], "start_seconds": source["start_seconds"],
                            "end_seconds": source["end_seconds"], "context": [], field: records}
                return {"chapter": {"chapter_id": "local", "title": "局部资料", "core_question": "此处有哪些观点和依据？",
                                    "topics": [], "material_ranges": [interval]}}

            records = [{"text": source["text"]}] if field == "facts" else [source]
            groups = self.batches("extract", records, make)
            values = await self.pool([("extract", make(group)) for group in groups])
            short = "\n".join(fact["text"] for value in values for fact in value["facts"])
            if not short or len(short) >= len(source["text"]):
                raise AppError("model_input_budget", "同一时间点的超长材料提取后仍超限，检查点已保留。")
            payload["evidence"] = [*evidence[:index], {**source, "text": short}, *evidence[index + 1:]]
            extracted.add(source["id"])
        return (await self.pool([("outline", payload)]))[0]

    @staticmethod
    def local_outline_room(model, input_limit, title="", context="", content_type=None):
        payload = {"timed_sources": True, "evidence": [], "context": context}
        if title:
            payload["video_title"] = title
        if content_type:
            payload["content_type"] = content_type
        return input_limit - model.repair_input_reserve - model.input_characters("outline", payload)

    async def collect_segments(self):
        evidence = self.all_evidence
        plan = SegmentPlan(evidence, self.duration, measure=timed_source_characters)
        segments, previous, start = [], "", 0.0
        while start < self.duration:
            self.check()
            room = self.local_outline_room(self.model, self.settings.llm_input_text_limit, self.video_title, previous)
            if room <= 0:
                raise AppError("model_input_budget", "局部整理没有剩余材料空间，请提高输入预算。")
            _, pending = plan.ranges(start, room, later_room=room)
            _, end, left, right = pending[0]
            self.update(f"planning:{len(segments)}/{len(segments) + len(pending)}")
            summary = await self.local_outline(evidence[left:right], previous)
            ref = f"P{len(segments) + 1:02d}"
            segment = {"ref": ref, "start_seconds": start, "end_seconds": end,
                       "left": left, "right": right, **summary}
            atomic_json(self.path("segment_summary", {"ref": ref, "start": start, "end": end}), segment)
            segments.append(segment)
            previous, start = summary["video_summary"], end
        self.update(f"planning:{len(segments)}/{len(segments)}")
        return segments

    async def plan_segments(self, segments):
        self.update("global_planning")
        settings, model_settings = self.settings, self.model.settings
        if self.global_input_limit and self.global_input_limit > settings.llm_input_text_limit:
            self.settings = self.model.settings = replace(settings, llm_input_text_limit=self.global_input_limit)
        try:
            for payload in segment_inputs(segments):
                if self.video_title:
                    payload["video_title"] = self.video_title
                if self.fits("global_outline", payload):
                    plan, = await self.pool([("global_outline", payload)])
                    return {**plan, "chapters": [{**c, "chapter_id": f"C{i}"}
                                                 for i, c in enumerate(plan["chapters"], 1)]}
            raise AppError("global_input_budget", "局部资料已保存。请提高原模型连接的输入上限，然后重试此任务。")
        finally:
            self.settings, self.model.settings = settings, model_settings
