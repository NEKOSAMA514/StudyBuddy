"""有界异步生成；协调流程独占检查点写入和任务进度。"""
import asyncio
from ..analysis.callbacks import ChapterCallbacks
import json
import logging
import time
from bisect import bisect_left
from collections import deque
from contextlib import nullcontext
from copy import copy
from .versions import PROMPT_VERSION, digest
from .cleaned_material import CLEANING_VERSION, detailed_material
from ..analysis.checkpoints import checkpoint_path
from ..util.json_io import atomic_json
from ..analysis.activity import emit
from .schemas import SCHEMAS, FORMAT_VERSION, ground_chapters
from ..analysis.schemas import SourceIssue
from ..analysis.budgets import OUTPUT_TOKENS, MAX_BATCH_CHAPTERS
from ..analysis.markdown import normalize_heading_levels, validate_markdown
from .model_input import (chapter_material_groups, find_source_quote, outline_source_aliases, pack_chapter_material,
                          quote_source_text, split_chapter_context)
from .segments import FLOW_VERSION, SegmentPlan, preceding_context, outline_overhead
from ..errors import AppError, TaskPaused

logger = logging.getLogger("studybuddy")


def chapter_starts(chapters, anchors, end):
    """同一时刻的所有来源共享归属，按时间收拢同章的相邻起点。"""
    times = {item["id"]: item["start_seconds"] for item in anchors}
    owners = {}
    for index, chapter in enumerate(chapters):
        for identifier in chapter["start_anchor_ids"]:
            if identifier not in times:
                raise ValueError(f"invalid_boundary_anchor: {identifier} 不在本段原文中。请使用 evidence 提供的编号。")
            start = times[identifier]
            if start in owners and owners[start] != index:
                raise ValueError("conflicting_boundary_anchor: 同一时间的材料只能由一章认领。")
            owners[start] = index
    if not times or min(times.values()) not in owners:
        raise ValueError("missing_first_anchor: 必须由一个章节明确认领最早出现的材料。")
    starts = []
    for start, owner in sorted(owners.items()):
        if not starts or starts[-1][1] != owner:
            starts.append((start, owner))
    if starts[-1][0] > end:
        raise ValueError("invalid_boundary_anchor: 起点超出分段末尾。")
    return starts


class DetailedVideoGeneration:
    def __init__(self, task_id, model, settings, folder, evidence, duration, stop, checkpoint, update, timings,
                 publish=lambda result: None, segment_update=lambda progress: None, video_title="",
                 outline_ready=lambda summary: None, clipped_lines=None):
        self.model, self.settings, self.folder = model, settings, folder
        self.request_slots = asyncio.Semaphore(settings.llm_section_concurrency)
        self.segment_slots = nullcontext()
        self.stop, self.checkpoint, self.update, self.timings = stop, checkpoint, update, timings
        self.duration = duration
        self.video_title = video_title
        self.content_type = None
        self.publish, self.segment_update = publish, segment_update
        self.outline_ready = outline_ready
        self.range_start, self.range_end, self.chapter_offset = 0.0, duration, 0
        self.boundary, self.previous_chapter_outline = [], {}
        self.previous_segment_outline = {}
        self.phase_update = lambda phase: None
        self.outline_digest = None
        ordered = sorted(evidence, key=lambda e: (e["start_seconds"], e["end_seconds"], e["id"]))
        self.original = {f"E{i + 1}": item for i, item in enumerate(ordered)}
        aliases = {item["id"]: alias for alias, item in self.original.items()}
        self.evidence = [{**item, "id": aliases[item["id"]]} for item in detailed_material(folder, ordered, persist=True)]
        self.material_by_id = {item["id"]: item for item in self.evidence}
        self.clipped_lines = {}
        if clipped_lines:
            # 清洗可能删除或移动一行。只有原残片和前后完整读数仍能定位时才采用裁切提示。
            intact = {key for key, item in self.material_by_id.items()
                      if item["text"] == quote_source_text(self.original[key]).strip("\n")}
            for source, clips in clipped_lines.items():
                key = aliases[source]
                if key not in self.material_by_id:
                    continue
                original_lines = quote_source_text(self.original[key]).split("\n")
                cleaned_lines = self.material_by_id[key]["text"].split("\n")
                for line, before, after in clips:
                    before, after = aliases[before], aliases[after]
                    if not {before, after} <= intact:
                        # 完全相同的两次读数可能已合并，只在同章时允许用留下的一次核对残片。
                        if (not {before, after} & intact or {before, after} <= self.material_by_id.keys()
                                or quote_source_text(self.original[before]) != quote_source_text(self.original[after])):
                            continue
                    if original_lines == cleaned_lines:
                        position = line
                    elif original_lines.count(original_lines[line]) == cleaned_lines.count(original_lines[line]) == 1:
                        position = cleaned_lines.index(original_lines[line])
                    else:
                        continue
                    self.clipped_lines.setdefault(key, []).append((position, before, after))
        self.anchors = self.evidence
        self.common = {"task_id": task_id, "flow": FLOW_VERSION, "prompt": PROMPT_VERSION, "model": settings.llm_model,
                       "provider": settings.llm_provider, "base": settings.llm_base_url,
                       "stream": settings.llm_stream, "json_mode": settings.llm_json_mode,
                       "summary_prompt": settings.summary_prompt,
                       "input_limit": settings.llm_input_text_limit,
                       "source": digest(ordered), "cleaning": CLEANING_VERSION}
        if self.clipped_lines:
            self.common["clipped_lines"] = digest(self.clipped_lines)
        if settings.llm_output_tokens != OUTPUT_TOKENS:
            self.common["output_tokens"] = dict(settings.llm_output_tokens)
        if video_title:
            self.common["video_title"] = video_title
        self.base_common, self.all_evidence = self.common, self.evidence

    def check(self):
        if self.stop.is_set():
            raise TaskPaused()
        self.checkpoint()

    def fits(self, operation, payload, reserve=0):
        payload = self.input_payload(operation, payload)
        size = self.model.input_characters(operation, payload)
        return size + self.model.repair_input_reserve + reserve <= self.settings.llm_input_text_limit

    # 用实际请求计量装包，过长材料切片后仍保留来源和时间范围。
    def batches(self, operation, items, payload, reserve=0):
        """只在证据/信息边界拆分；单条过长时分片，原始 ID 和全文仍保留。"""
        if not self.fits(operation, payload([]), reserve):
            raise AppError("model_input_budget", "章节大纲与上下文超过输入预算，请在 API 配置的高级设置中增大输入上限。")
        groups, batch = [], []
        for item in items:
            remaining = dict(item)
            while not self.fits(operation, payload([remaining]), reserve):
                field = "text" if "text" in remaining else "quote"
                text = remaining.get(field, "")
                low, high = 0, len(text)
                while low < high:
                    middle = (low + high + 1) // 2
                    if self.fits(operation, payload([{**remaining, field: text[:middle]}]), reserve):
                        low = middle
                    else:
                        high = middle - 1
                if not low:
                    raise AppError("model_input_budget", "章节大纲与上下文没有留出材料空间，请在 API 配置的高级设置中增大输入上限。")
                if operation == "overview":
                    for separator in ("\n\n", "\n", "。", "！", "？", ". "):
                        boundary = text.rfind(separator, low // 2, low)
                        if boundary >= 0:
                            low = boundary + len(separator)
                            break
                if batch:
                    groups.append(batch)
                    batch = []
                groups.append([{**remaining, field: text[:low]}])
                remaining[field] = text[low:]
            if batch and not self.fits(operation, payload([*batch, remaining]), reserve):
                groups.append(batch)
                batch = []
            batch.append(remaining)
        if batch:
            groups.append(batch)
        return groups

    def path(self, operation, payload):
        payload = self.input_payload(operation, payload)
        key = {**self.common, "input": payload}
        if operation in {"extract", "chapters", "chapter", "overview", "issue_quotes"}:
            key["outline"] = self.outline_digest
        return checkpoint_path(self.folder, self.common["task_id"], FORMAT_VERSION, operation, digest(key))

    def input_payload(self, operation, payload):
        if self.video_title and operation in {"outline", "chapters", "extract", "overview"}:
            payload = {**payload, "video_title": self.video_title}
        if self.content_type and isinstance(payload, dict):
            payload = {**payload, "content_type": self.content_type}
        return payload

    def validate(self, operation, payload, value):
        value = SCHEMAS[operation].model_validate(value).model_dump()
        if operation == "outline":
            if payload.get("content_type") and value["content_type"] != payload["content_type"]:
                raise ValueError("content_type_must_match_planned_video_type")
            chapters = value["chapters"]
            aliases = {alias: original for original, alias in outline_source_aliases(payload.get("evidence", [])).items()}
            for chapter in chapters:
                chapter["start_anchor_ids"] = [aliases.get(i, i) for i in chapter["start_anchor_ids"]]
            chapter_starts(chapters, payload["anchors"], self.range_end)
        elif operation == "chapters":
            expected = [item["chapter_id"] for item in payload["chapters"]]
            if [item["chapter_id"] for item in value["chapters"]] != expected:
                raise ValueError("chapter_ids_must_match_request_order")
            for request, chapter in zip(payload["chapters"], value["chapters"]):
                validate_markdown(chapter["markdown"])
                if chapter["issues"]:
                    _, sources = pack_chapter_material(request)
                    for issue in chapter["issues"]:
                        identifiers = []
                        quote = issue["quote"]
                        for identifier in issue["evidence_ids"]:
                            originals = sources.get(identifier)
                            if originals is None:
                                identifiers.append(identifier)
                                continue
                            matches = [item["id"] for item in originals if quote and find_source_quote(quote, (item,))]
                            identifiers.extend(matches or (item["id"] for item in originals))
                        issue["evidence_ids"] = list(dict.fromkeys(identifiers))
        elif operation == "issue_quotes":
            expected = payload["repairs"]
            repairs = value["repairs"]
            if [(i["chapter_id"], i["block_index"]) for i in repairs] != [
                    (i["chapter_id"], i["block_index"]) for i in expected]:
                raise ValueError("issue_quote_repairs_must_match_request_order")
            sources = {i["id"]: i for i in payload["sources"]}
            for item, request in zip(repairs, expected):
                quote = find_source_quote(item["quote"], (sources[i] for i in request["evidence_ids"]))
                if quote is None:
                    raise ValueError("issue_quote_must_be_original_text")
                item["quote"] = quote
        return value

    def body_path(self, chapter):
        return getattr(self, "body_paths", {}).get(chapter["chapter_id"], self.path("chapter", chapter))

    async def pool(self, jobs, completed=lambda job, value: None):
        """回调可返回就绪作业；共用调度与缓存，返回初始作业的有序结果。"""
        initial = list(jobs)
        jobs, results, active = [], [], {}
        pending, ready = deque(), deque()
        self.failed_job = None
        keys, aliases = {}, {}
        failure = None
        partials = deque()
        partial_ready = asyncio.Event()

        async def generate(operation, payload, validate):
            async with self.segment_slots, self.request_slots:
                self.check()
                return await self.model.generate(operation, payload, validate)

        def save_chapters(payload, value):
            for draft in value["chapters"]:
                draft["markdown"] = normalize_heading_levels(draft["markdown"], target_level=4)
                request = next(c for c in payload["chapters"] if c["chapter_id"] == draft["chapter_id"])
                atomic_json(self.body_path(request), draft)

        # 协调循环统一写入单章检查点，完成后才解除模型客户端的保存等待。
        def collect_partials():
            partial_ready.clear()
            while partials:
                payload, draft, saved = partials.popleft()
                request = next(c for c in payload["chapters"] if c["chapter_id"] == draft["chapter_id"])
                single = {"chapters": [request]}
                value = self.validate("chapters", single, {"chapters": [draft]})
                save_chapters(single, value)
                emit(self.model, "saved", operation="chapters")
                register(completed(("chapters", single), value) or [], priority=True)
                if not saved.done():
                    saved.set_result(None)

        def register(new_jobs, priority=False):
            missing = []
            for operation, payload in new_jobs:
                self.check()
                payload = self.input_payload(operation, payload)
                index = len(jobs)
                jobs.append((operation, payload))
                results.append(None)
                cache = self.path(operation, payload)
                if cache in keys:
                    original = keys[cache]
                    aliases[original].append(index)
                    if results[original] is not None:
                        ready.append((index, results[original]))
                else:
                    keys[cache], aliases[index] = index, [index]
                    if cache.exists():
                        value = self.validate(operation, payload, json.loads(cache.read_text(encoding="utf-8")))
                        emit(self.model, "cached", operation=operation)
                        ready.append((index, value))
                        logger.info("task=%s operation=%s cached=true", self.common["task_id"], operation)
                    else:
                        missing.append(index)
            if priority:
                pending.extendleft(reversed(missing))
            else:
                pending.extend(missing)

        def publish(index, value):
            for copy in list(aliases.get(index, [index])):
                results[copy] = value
                # 回调只在协调流程执行；就绪的后续请求优先领取同一并发名额。
                register(completed(jobs[copy], value) or [], priority=True)

        # 先核对整组已有缓存，避免发现损坏缓存前已经发出新请求。
        register(initial)
        stopped = asyncio.create_task(self.stop.wait())

        def collect():
            nonlocal failure
            for future in sorted([f for f in active if f.done()], key=lambda f: active[f][0]):
                index, tick = active.pop(future)
                if future.cancelled():
                    continue
                operation, payload = jobs[index]
                try:
                    value = self.validate(operation, payload, future.result())
                    emit(self.model, "saving", operation=operation)
                    if operation == "chapters":
                        save_chapters(payload, value)
                    atomic_json(self.path(operation, payload), value)
                    publish(index, value)
                    emit(self.model, "saved", operation=operation)
                    logger.info("task=%s operation=%s job=%s cached=false duration=%.3f estimated_input=%s input_unit=%s",
                                self.common["task_id"], operation, self.path(operation, payload).stem, time.monotonic() - tick,
                                self.model.input_characters(operation, payload),
                                "characters")
                except Exception as exc:
                    if failure is None:
                        failure = exc
                        self.failed_job = jobs[index]
                    elif self.model.diagnostics:
                        self.model.diagnostics.record("model_parallel_failed", "另一项模型调用失败。", exc,
                                                      task_id=self.common["task_id"], operation=operation)

        try:
            while active or pending or ready:
                collect_partials()
                try:
                    self.check()
                except TaskPaused as exc:
                    failure = exc
                while failure is None and ready:
                    index, value = ready.popleft()
                    try:
                        publish(index, value)
                    except Exception as exc:
                        failure, self.failed_job = exc, jobs[index]
                while failure is None and pending and len(active) < self.settings.llm_section_concurrency:
                    index = pending.popleft()
                    operation, payload = jobs[index]
                    try:
                        if not self.fits(operation, payload):
                            raise AppError("model_input_budget", "模型输入超过预算，未发出请求。")
                        self.check()
                    except (TaskPaused, AppError) as exc:
                        failure = exc
                        break
                    validate = lambda value, op=operation, data=payload: self.validate(op, data, value)
                    if operation == "chapters":
                        def chapter(draft, data=payload):
                            request = next(c for c in data["chapters"] if c["chapter_id"] == draft["chapter_id"])
                            return self.validate("chapters", {"chapters": [request]}, {"chapters": [draft]})["chapters"][0]
                        # 回调只排入待保存章节，返回的 Future 由协调循环写盘后确认。
                        def accept(draft, data=payload):
                            saved = asyncio.get_running_loop().create_future()
                            partials.append((data, draft, saved))
                            partial_ready.set()
                            return saved
                        validate = ChapterCallbacks(validate, chapter, accept)
                    chapter_ids = ([item["chapter_id"] for item in payload["chapters"]] if operation == "chapters"
                                   else [payload["chapter"]["chapter_id"]] if operation == "extract" else [])
                    logger.info("task=%s operation=%s job=%s chapters=%s started=true", self.common["task_id"], operation,
                                self.path(operation, payload).stem, chapter_ids)
                    active[asyncio.create_task(generate(operation, payload, validate))] = (index, time.monotonic())
                if failure is None and active:
                    partial_wait = asyncio.create_task(partial_ready.wait())
                    try:
                        await asyncio.wait([*active, stopped, partial_wait], return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        partial_wait.cancel()
                        await asyncio.gather(partial_wait, return_exceptions=True)
                collect_partials()
                collect()
                if self.stop.is_set():
                    failure = TaskPaused()
                if failure is not None:
                    for future in active:
                        if not future.done():
                            future.cancel()
                    if active:
                        await asyncio.gather(*active, return_exceptions=True)
                    collect_partials()
                    collect()  # 取消边界上已经成功返回的结果仍保存。
                    self.check()  # 已提交的主动停止优先于失败。
                    raise failure
            self.check()
            return results[:len(initial)]
        finally:
            stopped.cancel()
            for future in active:
                future.cancel()
            await asyncio.gather(stopped, *active, return_exceptions=True)
            collect_partials()
            collect()  # Pipeline 取消生成协程时也收集已完成响应。

    def anchor_payload(self, ids=None):
        return [{"id": item["id"], "start_seconds": item["start_seconds"]}
                for item in self.anchors if ids is None or item["id"] in ids]

    async def planning(self):
        evidence = self.evidence
        self.prepared = None
        payload = {"anchors": self.anchor_payload(), "evidence": evidence, "context": self.previous_segment_outline}
        if not self.fits("outline", payload):
            # 不能再按证据记录分段时，在段内提取；原文及独立上下文仍完整保留。
            chapter = {"chapter_id": f"C{self.chapter_offset + 1}", "title": "当前片段",
                       "core_question": "材料主要阐述了什么？", "topics": ["主要内容"], "context": self.boundary,
                       "previous_chapter_outline": self.previous_chapter_outline}
            material, previous, field, issues = evidence, None, "primary", []
            while True:
                make = lambda items: {"chapter": {**chapter, field: items, "context":
                    preceding_context(self.all_evidence, items[0]["start_seconds"])
                    if field == "primary" and items else self.boundary}}
                groups = self.batches("extract", material, make)
                values = await self.pool([("extract", make(group)) for group in groups])
                facts = [fact for value in values for fact in value["facts"]]
                issues.extend(issue for value in values for issue in value["issues"])
                text = "\n".join(fact["text"] for fact in facts)
                if not text or previous is not None and len(text) >= previous:
                    raise AppError("model_input_budget", "超长记录提取后仍无法放入规划范围，检查点已保留。")
                previous = len(text)
                payload["evidence"] = [{**self.anchors[0], "text": text}]
                payload["anchors"] = self.anchor_payload({self.anchors[0]["id"]})
                if self.fits("outline", payload):
                    self.prepared = {"facts": facts, "issues": issues}
                    break
                material, field = facts, "facts"
        outline = (await self.pool([("outline", payload)]))[0]
        self.content_type = outline["content_type"]
        return outline

    def assign(self, outline):
        plans = outline["chapters"]
        starts = chapter_starts(plans, self.evidence, self.range_end)
        times = [item["start_seconds"] for item in self.evidence]
        chapters = []
        for index, plan in enumerate(plans):
            chapters.append({**plan, "chapter_id": f"C{self.chapter_offset + index + 1}",
                             "time_ranges": [], "primary": [], "context": {},
                             "previous_chapter_outline": {key: value for key, value in
                                 (plans[index - 1] if index else self.previous_chapter_outline).items()
                                 if key in {"title", "core_question", "topics"}}})
        left = 0
        for i, (start, owner) in enumerate(starts):
            last = i + 1 == len(starts)
            end = self.range_end if last else starts[i + 1][0]
            right = len(times) if last else bisect_left(times, end, lo=left)
            chapter = chapters[owner]
            chapter["time_ranges"].append({"start_seconds": start, "end_seconds": end})
            chapter["primary"].extend(self.evidence[left:right])
            chapter["context"].update((item["id"], item) for item in preceding_context(self.all_evidence, start))
            left = right
        for chapter in chapters:
            if not chapter["primary"]:
                raise ValueError("chapter_has_no_primary_evidence")
            chapter["context"] = list(chapter["context"].values())
            if len(chapter["time_ranges"]) == 1:
                chapter.update(chapter["time_ranges"][0])
        if getattr(self, "prepared", None):
            chapters[0].update(self.prepared)
        return chapters

    def chapter_clips(self, chapter):
        groups = chapter_material_groups(chapter)
        clips = {}
        for group in groups:
            group_clips = {}
            for item in (*group["primary"], *group["context"]):
                key = item["id"]
                for line, before, after in self.clipped_lines.get(key, ()):
                    if before not in self.material_by_id or after not in self.material_by_id:
                        if not all(group["start_seconds"] <= self.original[i]["start_seconds"] < group["end_seconds"]
                                   for i in (before, key, after)):
                            continue
                        before = after = before if before in self.material_by_id else after
                    group_clips.setdefault(key, []).append((line, before, after))
            if len(groups) == 1:
                return group_clips
            if group_clips:
                clips[group["range_index"]] = group_clips
        return clips

    # 小章节直接合批，超预算章节先提取事实，并只补写缺失章节。
    async def writing(self, chapters, video_summary):
        drafts, small, jobs, rounds = {}, [], [], {}
        chapter_clips = {}
        self.body_paths = {c["chapter_id"]: self.path("chapter", {"video_summary": video_summary, "chapter": c}) for c in chapters}
        for chapter in chapters:
            if self.clipped_lines:
                chapter_clips[chapter["chapter_id"]] = self.chapter_clips(chapter)
            cache = self.body_path(chapter)
            if cache.exists():
                value = self.validate("chapters", {"chapters": [chapter]},
                                      {"chapters": [json.loads(cache.read_text(encoding="utf-8"))]})
                drafts[chapter["chapter_id"]] = value["chapters"][0]
                emit(self.model, "cached", operation="chapters")
                logger.info("task=%s operation=chapter chapter=%s cached=true", self.common["task_id"], chapter["chapter_id"])
        if drafts:
            self.update(f"summarizing:{len(drafts)}/{len(chapters)}")
        def payload(group):
            sent = []
            for chapter in group:
                request = {key: value for key, value in chapter.items() if key != "primary" or "facts" not in chapter}
                if clips := chapter_clips.get(chapter["chapter_id"]):
                    request["clipped_lines"] = clips
                sent.append(request)
            return {"video_summary": video_summary, "chapters": sent}
        def extracting(chapter, requests, previous=None):
            rounds[chapter["chapter_id"]] = (chapter, [self.path(*job) for job in requests], {}, previous)
            return requests
        def extract_requests(chapter, field):
            requests = []
            groups = chapter_material_groups(chapter)
            for group in groups:
                items, context = group[field], group["context"]
                crossing_ids = set()
                if len(groups) > 1:
                    crossing, context = split_chapter_context(group)
                    crossing_ids = {item["id"] for item in crossing}
                    if field == "primary":
                        items = [*crossing, *items]
                request = {key: value for key, value in {**chapter, **group}.items()
                           if key not in {"time_ranges", "clipped_lines"}}

                def make(batch):
                    preceding = context
                    if field == "primary" and batch:
                        start = max(group.get("start_seconds", 0), batch[0]["start_seconds"])
                        preceding = [item for item in preceding_context(self.all_evidence, start)
                                     if item["id"] not in crossing_ids]
                    return {"video_summary": video_summary, "chapter": {**request, field: batch, "context": preceding}}

                requests.extend(("extract", make(batch)) for batch in self.batches("extract", items, make))
            return requests
        def received(job, value):
            if job[0] == "chapters":
                changed = False
                for draft in value["chapters"]:
                    changed |= draft["chapter_id"] not in drafts
                    drafts[draft["chapter_id"]] = draft
                if changed:
                    self.update(f"summarizing:{len(drafts)}/{len(chapters)}")
                return []
            identifier = job[1]["chapter"]["chapter_id"]
            state = rounds.get(identifier)
            key = self.path(*job)
            if state is None or key not in state[1]:
                return []
            chapter, paths, values, previous = state
            if (index := job[1]["chapter"].get("range_index")) is not None:
                value = {**value, "facts": [{**fact, "range_index": index} for fact in value["facts"]]}
            values[key] = value
            if any(path not in values for path in paths):
                return []
            rounds.pop(identifier)
            reduced = {key: value for key, value in chapter.items() if key != "primary"}
            reduced.update(facts=[fact for path in paths for fact in values[path]["facts"]],
                           issues=[*chapter.get("issues", []), *[issue for path in paths for issue in values[path]["issues"]]])
            estimate = self.model.input_characters("chapters", self.input_payload("chapters", payload([reduced])))
            if previous is not None and estimate >= previous:
                raise AppError("model_input_budget", "章节信息仍超过预算，已保存检查点，请增大输入预算后重试。")
            if self.fits("chapters", payload([reduced])):
                return [("chapters", payload([reduced]))]
            if not reduced["facts"]:
                raise AppError("model_input_budget", "章节信息仍超过预算，已保存检查点，请增大输入预算后重试。")
            return extracting(reduced, extract_requests(reduced, "facts"), estimate)
        def flush():
            if small:
                jobs.append(("chapters", payload(list(small))))
                small.clear()
        for chapter in chapters:
            if chapter["chapter_id"] in drafts:
                continue
            if self.fits("chapters", payload([chapter])):
                if small and (len(small) == MAX_BATCH_CHAPTERS or
                              not self.fits("chapters", payload([*small, chapter]))):
                    flush()
                small.append(chapter)
            else:
                flush()
                jobs.extend(extracting(chapter, extract_requests(chapter, "primary")))
        flush()
        def expand(job):
            operation, data = job
            if operation == "chapters":
                group = [c for c in data["chapters"] if c["chapter_id"] not in drafts]
                if not group:
                    return []
                if self.path(*job).with_suffix(".split.json").exists() and len(group) > 1:
                    middle = len(group) // 2
                    return [item for part in (group[:middle], group[middle:])
                            for item in expand((operation, payload(part)))]
                return [(operation, payload(group))]
            return [job]
        while True:
            try:
                await self.pool([item for job in jobs for item in expand(job)], received)
                break
            except AppError as exc:
                failed = self.failed_job
                if exc.code != "model_output_truncated" or not failed or failed[0] != "chapters" or len(failed[1]["chapters"]) < 2:
                    raise
                atomic_json(self.path(*failed).with_suffix(".split.json"), {"reason": exc.code})
                # 保留已完成章节；只缩小实际截断的批次，不改正文长度。
                jobs = [failed, *[job for job in jobs if job != failed]]
        return [drafts[chapter["chapter_id"]] for chapter in chapters]

    def diagnostic(self, code, message, **details):
        logger.warning("task=%s code=%s %s details=%s", self.common["task_id"], code, message, details)
        if self.model.diagnostics:
            self.model.diagnostics.record(code, message, task_id=self.common["task_id"], **details)

    # 核对存疑项的证据归属和连续原文，必要时单独修正引文。
    async def source_issues(self, chapters, drafts):
        issues, repairs = [], []
        for chapter, draft in zip(chapters, drafts):
            primary = {item["id"] for item in chapter["primary"]}
            citable = primary | {item["id"] for group in chapter_material_groups(chapter)
                                 for item in split_chapter_context(group)[0]}
            allowed = primary | {item["id"] for item in chapter["context"]}
            for raw in draft["issues"]:
                try:
                    issue = SourceIssue.model_validate(raw).model_dump()
                except ValueError:
                    self.diagnostic("invalid_source_issue", "忽略无法解析的辅助存疑项。", chapter_id=chapter["chapter_id"])
                    continue
                ids = [i for i in issue["evidence_ids"] if i in allowed]
                if set(ids) != set(issue["evidence_ids"]) or not citable.intersection(ids):
                    self.diagnostic("invalid_issue_reference", "存疑来源无效，正文检查点保留。", chapter_id=chapter["chapter_id"])
                    if not issue["critical"]:
                        continue
                    # 仅保留章节层面的疑问；不把错误引文伪装成精确引用。
                    ids, issue["quote"] = [item["id"] for item in chapter["primary"]], None
                issue.update(evidence_ids=ids, chapter_id=chapter["chapter_id"], id=f"{chapter['chapter_id']}-I{len(issues) + 1}")
                issues.append(issue)
                quote = issue.get("quote")
                if quote:
                    issue["quote"] = find_source_quote(quote, (self.original[i] for i in ids))
                    if issue["quote"] is None:
                        repairs.append({"chapter_id": chapter["chapter_id"], "block_index": len(issues) - 1,
                                        "quote": quote, "reason": issue["reason"], "evidence_ids": ids})
        if repairs:
            def make(group):
                ids = list(dict.fromkeys(i for item in group for i in item["evidence_ids"]))
                return {"repairs": group, "sources": [{key: self.material_by_id[i][key] for key in ("id", "kind", "text")}
                                                      for i in ids]}
            try:
                groups = self.batches("issue_quotes", repairs, make)
                def received(job, result):
                    for repair in result["repairs"]:
                        issues[repair["block_index"]]["quote"] = repair["quote"]
                await self.pool([("issue_quotes", make(group)) for group in groups], received)
            except (AppError, ValueError) as exc:
                if isinstance(exc, AppError) and exc.code == "model_input_budget":
                    raise
                self.diagnostic("issue_quote_repair_failed", "辅助引文修正未完成，保留正文并降级处理存疑项。",
                                error_code=getattr(exc, "code", "invalid_model_output"))
        cleaned, seen = [], set()
        for issue in issues:
            quote = issue.get("quote")
            invalid = quote and find_source_quote(quote, (self.original[i] for i in issue["evidence_ids"])) is None
            if invalid or not quote:
                if not issue["critical"]:
                    continue
                issue["quote"] = None
            key = (issue["chapter_id"], tuple(issue["evidence_ids"]), issue["quote"], issue["reason"])
            if key not in seen:
                seen.add(key)
                issue["evidence_ids"] = [self.original[i]["id"] for i in issue["evidence_ids"]]
                cleaned.append(issue)
        return cleaned

    def assemble(self, chapters, drafts, issues):
        result = [{"chapter_id": chapter["chapter_id"], "title": chapter["title"], "markdown": draft["markdown"],
                   "evidence_ids": [self.original[i["id"]]["id"] for i in chapter["primary"]],
                   "time_ranges": chapter["time_ranges"]}
                  for chapter, draft in zip(chapters, drafts)]
        evidence = {item["id"]: item for item in self.original.values()}
        return ground_chapters(result, issues, evidence, self.duration, start=self.range_start, end=self.range_end,
                               format_version=FORMAT_VERSION, primary_ids=[self.original[i["id"]]["id"] for i in self.evidence])

    async def take_next_outline(self):
        if self.next_outline is None:
            return None
        task, slots = self.next_outline
        # 前段已发布，超长材料的多个提取请求现在可以使用全部并发名额。
        for _ in range(self.settings.llm_section_concurrency - 1):
            slots.release()
        result = await task
        self.next_outline = None
        return result

    async def generate_segment(self, preview, start_next_outline):
        for stage in ("planning", "summarizing"):
            self.phase_update(stage)
            self.update(stage if stage == "planning" else f"summarizing:0/{len(chapters)}")
            tick = time.monotonic()
            try:
                if stage == "planning":
                    prepared = await self.take_next_outline()
                    if prepared is None:
                        outline = await self.planning()
                    else:
                        outline, self.prepared = prepared
                        self.content_type = outline["content_type"]
                    self.outline_digest = digest(outline)
                    chapters = self.assign(outline)
                    if preview:
                        self.outline_ready(outline["video_summary"])
                    elif self.range_end < self.duration and self.settings.llm_section_concurrency > 1:
                        following = copy(self)
                        following.segment_slots = asyncio.Semaphore(1)
                        task = asyncio.create_task(start_next_outline(following, outline))
                        self.next_outline = task, following.segment_slots
                        # 让下一段先领取一个请求名额，避免被当前段的整批正文排在后面。
                        await asyncio.sleep(0)
                else:
                    drafts = await self.writing(chapters, outline["video_summary"])
                    self.phase_update("issues")
                    issues = await self.source_issues(chapters, drafts)
                    body = self.assemble(chapters, drafts, issues)
            finally:
                elapsed = round(time.monotonic() - tick, 3)
                self.timings[stage] = round(self.timings.get(stage, 0) + elapsed, 3)
                logger.info("task=%s stage=%s duration=%.3f", self.common["task_id"], stage, elapsed)
        return {"outline": outline, "drafts": drafts, "chapters": body, "source_issues": issues}

    def overview_payload(self, records):
        return {"video_summaries": [record["outline"]["video_summary"] for record in records]}

    async def overview(self, records):
        payload = self.overview_payload(records)
        make = lambda items: {"video_summaries": [item["text"] for item in items]}
        while not self.fits("overview", payload):
            previous = self.model.input_characters("overview", self.input_payload("overview", payload))
            groups = self.batches("overview", [{"text": summary} for summary in payload["video_summaries"]], make)
            values = await self.pool([("overview", make(group)) for group in groups])
            payload = {"video_summaries": ["\n\n".join(value["overview_paragraphs"]) for value in values]}
            if self.model.input_characters("overview", self.input_payload("overview", payload)) >= previous:
                raise AppError("model_input_budget", "视频主题导览汇总未收敛，已保存全部正文和成功检查点。")
        return (await self.pool([("overview", payload)]))[0]

    # 按时间分段接续已保存记录，发布分段正文后再汇总整体导览。
    async def run(self):
        self.request_slots = asyncio.Semaphore(self.settings.llm_section_concurrency)
        self.next_outline = None
        try:
            return await self.run_segments()
        finally:
            if self.next_outline is not None:
                task, _ = self.next_outline
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def run_segments(self):
        self.check()
        if not self.all_evidence:
            raise AppError("no_evidence", "清洗后没有可用于生成详尽笔记的文字。")
        self.content_type = None
        all_evidence, base = self.all_evidence, self.base_common
        self.common = base
        manifest_path = self.path("segments", {"end_seconds": self.duration,
                                              "evidence_ids": [item["id"] for item in all_evidence]})
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else []
        plan = SegmentPlan(all_evidence, self.duration)
        limit = self.settings.llm_input_text_limit
        base_overhead = outline_overhead(self.model, self.video_title)
        generation_key = digest(base)
        records, body, issues = [], [], []
        self.previous_chapter_outline = {}
        self.previous_segment_outline = {}
        next_start = 0.0
        segmented, total = False, 1
        guides = []

        def progress(segment, completed, phase):
            if segmented:
                self.segment_update({"generation_key": generation_key, "current": segment["index"],
                    "completed": completed, "total": total, "start_seconds": segment["start_seconds"],
                    "end_seconds": segment["end_seconds"], "phase": phase})

        def outline_context(outline):
            return {"video_summary": outline["video_summary"],
                    "chapters": [{key: chapter[key] for key in ("title", "core_question", "topics")}
                                 for chapter in outline["chapters"]]}

        def configure_segment(flow, index, next_start, chapter_offset, previous):
            self.check()
            overhead, later_room = base_overhead, None
            if previous:
                overhead = outline_overhead(self.model, self.video_title, previous, flow.content_type)
                if overhead >= limit:
                    raise AppError("model_input_budget", "上一段大纲占满输入空间，请提高生成输入上限后重新生成笔记。")
                later_room = limit - base_overhead - len(flow.content_type)
            split, pending = plan.ranges(next_start, limit - overhead, later_room)
            start, end, left, right = pending[0]
            flow.evidence = flow.anchors = all_evidence[left:right]
            description = {"index": index, "start_seconds": start, "end_seconds": end,
                           "evidence_ids": [item["id"] for item in flow.evidence]}
            if index <= len(manifest) and manifest[index - 1] != description:
                raise AppError("invalid_checkpoint", "分段检查点与原文不一致，请重新生成笔记。")
            flow.range_start, flow.range_end, flow.chapter_offset = start, end, chapter_offset
            flow.previous_segment_outline = previous
            flow.previous_chapter_outline = previous["chapters"][-1] if previous else {}
            flow.boundary = preceding_context(all_evidence, start)
            flow.common = {**base, "segment": description, "context": digest(flow.boundary),
                           "previous_outline": digest(previous)}
            flow.outline_digest = None
            flow.prepared = None
            return description, split, index - 1 + len(pending)

        async def start_next_outline(following, outline):
            # 段内来源、缓存键和提取结果各自独立；模型客户端和请求名额与当前正文共用。
            description, _, _ = configure_segment(following, following.common["segment"]["index"] + 1,
                following.range_end, following.chapter_offset + len(outline["chapters"]), outline_context(outline))
            if following.path("segment", description).exists():
                return None
            next_outline = await following.planning()
            return next_outline, following.prepared

        while next_start < self.duration:
            index = len(records) + 1
            segment, split, total = configure_segment(self, index, next_start, len(body), self.previous_segment_outline)
            segmented = segmented or split
            if not records:
                logger.info("task=%s source_characters=%s segments=%s",
                            base["task_id"], sum(len(item["text"]) for item in all_evidence), total)
            if index > len(manifest):
                manifest.append(segment)
                atomic_json(manifest_path, manifest)
            cache = self.path("segment", segment)
            self.phase_update = lambda phase, s=segment: progress(s, s["index"] - 1, phase)
            if cache.exists():
                await self.take_next_outline()
                record = json.loads(cache.read_text(encoding="utf-8"))
                record["outline"] = self.validate("outline", self.input_payload("outline", {"anchors": self.anchor_payload()}), record["outline"])
                self.content_type = record["outline"]["content_type"]
                self.validate("chapters", {"chapters": record["chapters"]}, {"chapters": record["drafts"]})
                expected_ids = [f"C{self.chapter_offset + index + 1}" for index in range(len(record["chapters"]))]
                if (len(record["chapters"]) != len(record["outline"]["chapters"]) or
                        [chapter["chapter_id"] for chapter in record["chapters"]] != expected_ids or
                        any(chapter["markdown"] != draft["markdown"] for chapter, draft in zip(record["chapters"], record["drafts"]))):
                    raise AppError("invalid_checkpoint", "片段正文、编号或衔接检查点不一致。")
                expected = self.assign(record["outline"])
                for chapter, saved in zip(expected, record["chapters"], strict=True):
                    ids = [self.original[item["id"]]["id"] for item in chapter["primary"]]
                    if (saved["evidence_ids"] != ids or saved["time_ranges"] != chapter["time_ranges"]
                            or saved["title"] != chapter["title"]):
                        raise AppError("invalid_checkpoint", "片段检查点的章节区间或材料归属与大纲不一致。")
                ground_chapters(record["chapters"], record["source_issues"],
                                {item["id"]: item for item in self.original.values()}, self.duration,
                                start=self.range_start, end=self.range_end, format_version=FORMAT_VERSION,
                                primary_ids=[self.original[i["id"]]["id"] for i in self.evidence])
                if not segmented:
                    self.outline_ready(record["outline"]["video_summary"])
                logger.info("task=%s segment=%s cached=true", base["task_id"], segment["index"])
                emit(self.model, "cached", message=f"复用已完成的第 {segment['index']} 段笔记")
            else:
                record = await self.generate_segment(not segmented, start_next_outline)
                atomic_json(cache, record)
            records.append(record)
            body.extend(record["chapters"])
            issues.extend(record["source_issues"])
            self.previous_segment_outline = outline_context(record["outline"])
            if segmented:
                guides.append({"index": segment["index"], "start_seconds": self.range_start,
                               "end_seconds": self.range_end, "first_chapter_id": record["chapters"][0]["chapter_id"],
                               "summary": record["outline"]["video_summary"]})
            progress(segment, segment["index"], "completed")
            self.publish({"format_version": FORMAT_VERSION, "note_style": "detailed", "content_type": self.content_type, "title": "", "tags": [], "overview_paragraphs": [],
                          "chapters": list(body), "segment_guides": list(guides), "source_issues": list(issues), "complete": False,
                          "covered_until_seconds": self.range_end, "completed_segments": segment["index"],
                          "total_segments": total, "generation_key": generation_key,
                          "evidence_ids": list(dict.fromkeys(i for chapter in body for i in chapter["evidence_ids"]))})
            next_start = self.range_end
        if len(manifest) != len(records):
            raise AppError("invalid_checkpoint", "分段检查点与原文不一致，请重新生成笔记。")
        self.check()
        self.common, self.evidence = base, all_evidence
        self.boundary = []
        self.outline_digest = digest([record["outline"] for record in records])
        progress(segment, len(records), "overview")
        self.update("finalizing")
        tick = time.monotonic()
        try:
            metadata = await self.overview(records)
        finally:
            self.timings["finalizing"] = round(time.monotonic() - tick, 3)
        return {"format_version": FORMAT_VERSION, "note_style": "detailed", "content_type": self.content_type, **metadata, "chapters": body, "source_issues": issues,
                "segment_guides": guides,
                "complete": True, "covered_until_seconds": self.duration, "completed_segments": len(records),
                "total_segments": len(records), "generation_key": generation_key}
