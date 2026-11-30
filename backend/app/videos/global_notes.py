"""详尽 v5：整片规划、逐章保存正文，沿用规划中的整体概览。"""
import json
from time import monotonic

from ..analysis.markdown import validate_markdown
from ..util.json_io import atomic_json
from .global_material import build_final_chapters, interval_sources, resolve_chapter
from .global_planning import TimedDraft, TimedExtract
from .segment_planning import SegmentPlanning
from .model_input import find_source_quote
from .schemas import ground_detailed_result
from .versions import GLOBAL_FLOW_VERSION, digest, global_prompt_version


class GlobalVideoGeneration(SegmentPlanning):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.common.update(flow=GLOBAL_FLOW_VERSION, prompt=global_prompt_version())

    def timed_issues(self, issues, ids):
        result = []
        for issue in issues:
            if "source_seconds" in issue:
                issue = dict(issue)
                start = issue.pop("source_seconds")
                candidates = [i for i in ids if self.original[i]["start_seconds"] == start]
                matches = [i for i in candidates if find_source_quote(issue.get("quote") or "", [self.original[i]])]
                issue["evidence_ids"] = matches or candidates
            result.append(issue)
        return result

    def validate(self, operation, payload, value):
        if operation == "extract":
            result = TimedExtract.model_validate(value).model_dump(exclude_none=True)
            chapter = payload["chapter"]
            if chapter["chapter_id"] != "local":
                interval, = chapter["material_ranges"]
                for fact in result["facts"]:
                    if "first" not in fact or "last" not in fact:
                        raise ValueError("提取信息必须保留首末原文起始秒")
                    interval_sources(interval, fact["first"], fact["last"])
                ids = ([e["id"] for e in interval["primary"]] if "primary" in interval else
                       [i for f in interval["facts"] for i in f["evidence_ids"]])
                result["issues"] = self.timed_issues(result["issues"], ids)
            return result
        if operation != "chapters":
            return super().validate(operation, payload, value)
        drafts = [TimedDraft.model_validate({k: v for k, v in d.items() if k != "summary"}).model_dump()
                  for d in value["chapters"]]
        if len(drafts) != len(payload["chapters"]):
            raise ValueError("正文必须包含请求中的每章")
        for draft, chapter in zip(drafts, payload["chapters"]):
            if draft["chapter_id"] != chapter["chapter_id"]:
                raise ValueError("正文的章号和顺序必须与请求一致")
            validate_markdown(draft["markdown"])
            by_ref = {r["range_id"]: r for r in chapter["material_ranges"]}
            spans = draft["source_ranges"]
            for span in spans:
                if span["segment_ref"] not in by_ref:
                    raise ValueError("回看范围引用了本章未读取的处理段")
                interval_sources(by_ref[span["segment_ref"]], span["first"], span["last"])
            ids = dict.fromkeys(i for r in by_ref.values() for i in (
                [e["id"] for e in r["primary"]] if "primary" in r else [i for f in r["facts"] for i in f["evidence_ids"]]))
            draft["issues"] = self.timed_issues(draft["issues"], ids)
        return {"chapters": drafts}

    async def run(self):
        async def timed(stage, work, *args):
            tick = monotonic()
            try:
                return await work(*args)
            finally:
                self.timings[stage] = round(monotonic() - tick, 3)

        self.check()
        self.content_type, self.outline_digest = None, None
        segments = await timed("planning", self.collect_segments)
        plan = await timed("global_planning", self.plan_segments, segments)
        self.content_type = plan["content_type"]
        self.outline_digest = digest({"plan": plan, "segments": segments})
        generation_key = digest({"common": self.common, "outline": self.outline_digest})
        evidence = {item["id"]: item for item in self.original.values()}
        starts = {e["start_seconds"]: e["id"] for e in evidence.values()}
        chapters = build_final_chapters(plan["chapters"], segments, self.all_evidence, self.clipped_lines)
        selected = {}

        def chapter_for(chapter, draft):
            key = chapter["chapter_id"]
            if key not in selected:
                selected[key] = resolve_chapter(chapter, draft["source_ranges"])
            return selected[key]

        def snapshot(drafts, issues, completed, complete=False):
            body = []
            for chapter, draft in zip(chapters, drafts):
                used = chapter_for(chapter, draft)
                body.append({"chapter_id": chapter["chapter_id"], "title": chapter["title"], "markdown": draft["markdown"],
                             "time_ranges": used["time_ranges"], "evidence_ids": [self.original[e["id"]]["id"] for e in used["primary"]]})
            ids = list(dict.fromkeys(i for chapter in body for i in chapter["evidence_ids"]))
            # 横跨下一段的长字幕按下一条材料的真实起点截断，读取时也能核验这个端点。
            boundary_ids = [starts[r["end_seconds"]] for c in body for r in c["time_ranges"] if r["end_seconds"] in starts]
            references = [identifier for issue in issues for identifier in issue["evidence_ids"]]
            result = {"format_version": self.checkpoint_version, "note_style": "detailed", "content_type": self.content_type,
                      "title": plan["video_title"], "tags": plan["tags"], "overview_paragraphs": [plan["overview"]], "chapters": body,
                      "source_issues": issues, "evidence_ids": ids, "source_ids": list(dict.fromkeys([*ids, *references, *boundary_ids])),
                      "complete": complete, "range_selection": "chapter",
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
            return final

        self.publish(snapshot([], [], 0))
        return await timed("summarizing", write_body)
