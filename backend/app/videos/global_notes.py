"""详尽 v5：按原片收集连续资料单元，供一次全局章节规划使用。"""
from bisect import bisect_left
from itertools import pairwise

from ..errors import AppError
from ..util.json_io import atomic_json
from .detailed import DetailedVideoGeneration
from .global_planning import LocalOutline, configure_global_model, global_inputs, validate_global_plan
from .model_input import timed_source_characters
from .segments import SegmentPlan


class GlobalVideoGeneration(DetailedVideoGeneration):
    checkpoint_version = 5

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        configure_global_model(self.model)
        self.common["flow"] = "video-flow-v21-global-chapters"
        for item in self.evidence:
            speaker = self.original[item["id"]].get("speaker")
            if speaker:
                item["speaker"] = speaker

    def validate(self, operation, payload, value):
        if operation == "global_outline":
            return validate_global_plan(value, self.local_ids)
        if operation != "outline":
            return super().validate(operation, payload, value)
        outline = LocalOutline.model_validate(value).model_dump()
        if payload.get("content_type") and outline["content_type"] != payload["content_type"]:
            raise ValueError("content_type 必须沿用首段类型")
        starts = [item["start_seconds"] for item in outline["local_items"]]
        evidence = payload["evidence"]
        available = {item["start_seconds"] for item in evidence}
        if starts[0] != evidence[0]["start_seconds"] or any(s not in available for s in starts):
            raise ValueError("首项必须从首条原文开始，各 start_seconds 必须复制当前材料的真实起始秒")
        if any(a >= b for a, b in pairwise(starts)):
            raise ValueError("局部单元起点必须严格递增，同一时刻的记录共同归属")
        return outline

    async def local_outline(self, primary, previous):
        payload = {"timed_sources": True, "evidence": primary, "context": previous}
        if not self.fits("outline", payload):
            # 预算分段已保留最小的同起点证据组；将这个不可再分的时间点的材料提取后规划。
            if primary[0]["start_seconds"] != primary[-1]["start_seconds"]:
                raise AppError("model_input_budget", "局部整理材料超过输入上限，请提高输入预算。")
            field, material = "primary", primary
            chapter = {"chapter_id": "local", "title": "局部资料", "core_question": "此处有哪些观点和依据？",
                       "topics": [], "context": [], "previous_chapter_outline": {}}
            while not self.fits("outline", payload):
                def make(items):
                    return {"chapter": {**chapter, field: items}}
                groups = self.batches("extract", material, make)
                values = await self.pool([("extract", make(group)) for group in groups])
                facts = [fact for value in values for fact in value["facts"]]
                short = "\n".join(fact["text"] for fact in facts)
                if not short or len(short) >= sum(len(item["text"]) for item in material):
                    raise AppError("model_input_budget", "同一时间点的超长材料提取后仍超限，检查点已保留。")
                payload["evidence"] = [{**primary[0], "text": short}]
                field, material = "facts", facts
        return (await self.pool([("outline", payload)]))[0]

    async def collect_local_items(self):
        evidence = self.all_evidence
        plan = SegmentPlan(evidence, self.duration, measure=timed_source_characters)
        segments, items = [], []
        start, previous = 0.0, ""
        while start < self.duration:
            self.check()
            empty = self.input_payload("outline", {"timed_sources": True, "evidence": [], "context": previous})
            room = self.settings.llm_input_text_limit - self.model.repair_input_reserve - self.model.input_characters("outline", empty)
            if room <= 0:
                raise AppError("model_input_budget", "局部整理没有剩余材料空间，请提高输入上限。")
            _, pending = plan.ranges(start, room)
            _, end, left, right = pending[0]
            self.update(f"planning:{len(segments)}/{len(segments) + len(pending)}")
            primary = evidence[left:right]
            outline = await self.local_outline(primary, previous)
            self.content_type = outline["content_type"]
            times = [item["start_seconds"] for item in primary]
            local = outline["local_items"]
            offsets = [bisect_left(times, item["start_seconds"]) for item in local] + [len(primary)]
            positions = [start, *[item["start_seconds"] for item in local[1:]], end]
            segment_items = []
            for i, unit in enumerate(local):
                item = {**unit, "id": f"L{len(items) + 1}", "start_seconds": positions[i], "end_seconds": positions[i+1],
                        "evidence_ids": [self.original[e["id"]]["id"] for e in primary[offsets[i]:offsets[i+1]]]}
                segment_items.append(item)
                items.append(item)
            previous = outline["video_summary"]
            segments.append(previous)
            atomic_json(self.path("local_items", {"start": start, "end": end}), segment_items)
            start = end
        self.update(f"planning:{len(segments)}/{len(segments)}")
        return segments, items

    async def plan_chapters(self, guides, items):
        self.local_ids = [item["id"] for item in items]
        self.update("global_planning")
        for payload in global_inputs(guides, items):
            if self.video_title:
                payload["video_title"] = self.video_title
            if self.fits("global_outline", payload):
                plan = (await self.pool([("global_outline", payload)]))[0]
                return [{**chapter, "chapter_id": f"C{i}"} for i, chapter in enumerate(plan["chapters"], 1)]
        raise AppError("global_input_budget", "全部局部资料已保存。请提高原模型连接的输入上限，然后重试此任务。")

    async def chapter_overview(self, chapters, drafts):
        records = [{"title": chapter["title"], "core_question": chapter["core_question"], "text": draft["summary"]}
                   for chapter, draft in zip(chapters, drafts, strict=True)]

        def payload(items):
            return {"chapter_summaries": [{**{k: v for k, v in item.items() if k != "text"}, "summary": item["text"]}
                                          for item in items]}

        while not self.fits("overview", payload(records)):
            before = self.model.input_characters("overview", self.input_payload("overview", payload(records)))
            batches = self.batches("overview", records, payload)
            parts = await self.pool([("overview", payload(group)) for group in batches])
            records = [{"text": "\n\n".join(part["overview_paragraphs"])} for part in parts]
            after = self.model.input_characters("overview", self.input_payload("overview", payload(records)))
            if after >= before:
                raise AppError("model_input_budget", "概览分批汇总后仍超限，全部章节正文已保存。")
        return (await self.pool([("overview", payload(records))]))[0]
