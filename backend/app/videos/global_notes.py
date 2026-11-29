"""详尽 v5：整片规划、逐章保存正文，再汇总概览。"""
import json
from bisect import bisect_left
from dataclasses import replace
from itertools import pairwise
from time import monotonic

from ..errors import AppError
from ..util.json_io import atomic_json
from .detailed import DetailedVideoGeneration
from .global_material import build_final_chapters
from .global_planning import LocalOutline, configure_global_model, global_inputs, validate_global_plan
from .model_input import timed_source_characters
from .schemas import ground_detailed_result
from .segments import SegmentPlan
from .versions import GLOBAL_FLOW_VERSION, digest, global_prompt_version


class GlobalVideoGeneration(DetailedVideoGeneration):
    checkpoint_version = 5

    def __init__(self, *args, global_input_limit=None, **kwargs):
        super().__init__(*args, **kwargs)
        configure_global_model(self.model)
        self.common.update(flow=GLOBAL_FLOW_VERSION, prompt=global_prompt_version())
        self.global_input_limit = global_input_limit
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
        extracted = set()
        while not self.fits("outline", payload):
            # 同一时刻不能再切段。按来源分别压缩，防止把同期画面或其他人的回答标成第一位说话人的话。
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

    async def collect_local_items(self):
        evidence = self.all_evidence
        plan = SegmentPlan(evidence, self.duration, measure=timed_source_characters)
        segments, items = [], []
        start, previous = 0.0, ""
        while start < self.duration:
            self.check()
            room = self.local_outline_room(self.model, self.settings.llm_input_text_limit, self.video_title,
                                           previous, self.content_type)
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
        settings, model_settings = self.settings, self.model.settings
        if self.global_input_limit and self.global_input_limit > settings.llm_input_text_limit:
            self.settings = self.model.settings = replace(settings, llm_input_text_limit=self.global_input_limit)
        try:
            fit = None
            for payload in global_inputs(guides, items):
                if self.video_title:
                    payload["video_title"] = self.video_title
                if self.path("global_outline", payload).exists():
                    fit = payload
                    break
                if fit is None and self.fits("global_outline", payload):
                    fit = payload
            if fit is None:
                raise AppError("global_input_budget", "全部局部资料已保存。请提高原模型连接的输入上限，然后重试此任务。")
            plan = (await self.pool([("global_outline", fit)]))[0]
            return [{**chapter, "chapter_id": f"C{i}"} for i, chapter in enumerate(plan["chapters"], 1)]
        finally:
            self.settings, self.model.settings = settings, model_settings

    async def run(self):
        async def timed(stage, work, *args):
            tick = monotonic()
            try:
                return await work(*args)
            finally:
                self.timings[stage] = round(monotonic() - tick, 3)

        self.check()
        self.content_type, self.outline_digest = None, None
        guides, items = await timed("planning", self.collect_local_items)
        plan = await timed("global_planning", self.plan_chapters, guides, items)
        self.outline_digest = digest({"chapters": plan, "local_items": items})
        generation_key = digest({"common": self.common, "outline": self.outline_digest})
        evidence = {item["id"]: item for item in self.original.values()}
        chapters = build_final_chapters(plan, items, self.all_evidence, self.original)
        planned = [{"chapter_id": chapter["chapter_id"], "title": chapter["title"], "time_ranges": chapter["time_ranges"],
                    "evidence_ids": [self.original[item["id"]]["id"] for item in chapter["primary"]]} for chapter in chapters]
        expected = [identifier for chapter in planned for identifier in chapter["evidence_ids"]]
        if len(expected) != len(self.original) or set(expected) != evidence.keys():
            raise AppError("invalid_evidence", "最终章节的原文归属未覆盖整部视频。")
        ground_detailed_result({"chapters": planned, "evidence_ids": expected, "source_issues": []},
                               evidence, self.duration, True)

        def snapshot(drafts, issues, completed, complete=False):
            body = [{**chapter, "markdown": draft["markdown"]} for chapter, draft in zip(planned, drafts)]
            ids = [identifier for chapter in body for identifier in chapter["evidence_ids"]]
            references = [identifier for issue in issues for identifier in issue["evidence_ids"]]
            result = {"format_version": self.checkpoint_version, "note_style": "detailed", "content_type": self.content_type,
                      "title": self.video_title, "tags": [], "overview_paragraphs": [], "chapters": body,
                      "source_issues": issues, "evidence_ids": ids, "source_ids": list(dict.fromkeys([*ids, *references])),
                      "complete": complete,
                      "published_chapters": len(body), "completed_chapters": completed, "total_chapters": len(chapters),
                      "generation_key": generation_key}
            result["chapters"], result["source_issues"] = ground_detailed_result(result, evidence, self.duration, complete)
            return result

        readable, visible_issues = [], []
        published_issues, checked_issues = [], None

        def issues_path(drafts):
            return self.path("source_issues", {"outline": self.outline_digest, "drafts": digest([d["issues"] for d in drafts])})

        def publish_prefix(saved):
            nonlocal published_issues, checked_issues
            if len(saved) == len(chapters):
                ordered = [saved[chapter["chapter_id"]] for chapter in chapters]
                path = issues_path(ordered)
                if path.exists():
                    checked_issues = json.loads(path.read_text(encoding="utf-8"))
            if checked_issues is None:
                for chapter in chapters[len(readable):]:
                    draft = saved.get(chapter["chapter_id"])
                    if draft is None:
                        break
                    readable.append(draft)
                    issues, _, anchors = self.prepare_source_issues([chapter], [draft])
                    visible_issues.extend(self.clean_source_issues(issues, anchors))
                if not readable:
                    return
                result = snapshot(readable, visible_issues, len(saved))
            else:
                result = snapshot(ordered, checked_issues, len(saved))
            self.publish(result)
            published_issues = result["source_issues"]

        async def write_body():
            self.update(f"summarizing:0/{len(chapters)}")
            drafts = await self.writing(chapters, "", publish_prefix)
            if checked_issues is None:
                issues = await self.source_issues(chapters, drafts)
                final = snapshot(drafts, issues, len(drafts), complete=True)
                atomic_json(issues_path(drafts), issues)
            else:
                final = snapshot(drafts, checked_issues, len(drafts), complete=True)
            if final["source_issues"] != published_issues:
                self.publish({**final, "complete": False})
            return drafts, final

        drafts, final = await timed("summarizing", write_body)
        self.update("finalizing")
        metadata = await timed("finalizing", self.chapter_overview, chapters, drafts)
        return {**final, **metadata}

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
