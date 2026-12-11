import asyncio
import json

from app.config import Settings
from app.videos.detailed import DetailedVideoGeneration
from app.videos.model_input import pack_chapter_material
from .fakes import FakeModel, WRITING_STRATEGY


def record(identifier, kind, start, end, text):
    return {"id": identifier, "kind": kind, "start_seconds": start, "end_seconds": end, "text": text}


def test_material_ranges_pack_independently_and_share_chapter_source_numbers():
    earlier = record("E1", "speech", 0, 2, "第一次的前文")
    crossing = record("E2", "frame", 5, 105, "两次开头都可见")
    before = record("E3", "frame", 11, 11, "前次完整读数")
    fragment = record("E4", "frame", 12, 12, "裁切读数")
    first = record("E5", "speech", 13, 14, "第一次讲解")
    later = record("E6", "speech", 95, 99, "第二次的前文")
    second = record("E7", "speech", 101, 102, "第二次讲解")
    after = record("E8", "frame", 110, 110, "后次完整读数")
    chapter = {"chapter_id": "C1", "time_ranges": [{"start_seconds": 10, "end_seconds": 20},
                                                    {"start_seconds": 100, "end_seconds": 110}],
               "context": [earlier, crossing, later], "primary": [before, fragment, first, second, after],
               "clipped_lines": {0: {"E4": [(0, "E3", "E8")]}}}

    sent, context_texts, sources = pack_chapter_material(chapter)
    assert context_texts == ["第一次的前文", "第二次的前文"]
    assert sent == {"chapter_id": "C1", "material_ranges": [
        {"primary": "> [F1] 两次开头都可见\n> [F2] 前次完整读数\n> [F3] 裁切读数\n[New_S1]\n第一次讲解"},
        {"primary": "> [F1] 两次开头都可见\n[New_S2]\n第二次讲解\n> [F4] 后次完整读数"}]}
    assert sources == {"F1": [crossing], "F2": [before], "F3": [fragment], "F4": [after],
                       "New_S1": [first], "New_S2": [second]}


def test_over_budget_material_ranges_preserve_grouping_through_recursive_extract(tmp_path):
    class Model(FakeModel):
        extracts, bodies, repairs = [], [], []

        async def generate(self, operation, payload, validate):
            assert self.input_characters(operation, payload) + self.repair_input_reserve <= self.settings.llm_input_text_limit
            sent = json.loads(self.messages(operation, payload)[-1]["content"])
            if operation == "extract":
                self.calls += 1
                request = payload["chapter"]
                index = request["range_index"]
                self.extracts.append((index, sent["chapter"]))
                text = ("甲" if index == 0 else "乙") * (1700 if "primary" in request else 10)
                return validate({"facts": [{"text": text}], "issues": []})
            if operation == "issue_quotes":
                self.calls += 1
                self.repairs.extend(sent["repairs"])
                assert [item["id"] for item in sent["sources"]] == ["E3"]
                return validate({"repairs": [{"chapter_id": "C1", "block_index": 0, "quote": "后次开头仍可见"}]})
            self.bodies.append(sent)
            value = await super().generate(operation, payload, validate)
            value["chapters"][0]["issues"] = [{"kind": "source_issue", "quote": "待修正引文", "evidence_ids": ["F1"],
                                               "reason": "需要核对", "critical": True}]
            return validate(value)

    model = Model(Settings(llm_input_text_limit=4200))
    original_first = "甲" * 2000 + "乙" * 1800 + "丙" * 1800
    original_second = "丁" * 2000 + "戊" * 1800 + "己" * 1800
    originals = [record("first", "speech", 0, 5, original_first), record("between", "speech", 70, 80, "另一章的内容"),
                 record("crossing", "frame", 95, 102, "后次开头仍可见"), record("second", "speech", 100, 103, original_second)]
    flow = DetailedVideoGeneration("multi-range", model, model.settings, tmp_path, originals, 110, asyncio.Event(),
                                   lambda: None, lambda _: None, {})
    plans = [{"title": "合并两次讲解", "core_question": "问题", "topics": ["主题"], "writing_mode": "知识讲解", "start_anchor_ids": ["E1", "E4"]},
             {"title": "另一章节", "core_question": "问题", "topics": ["另一主题"], "writing_mode": "知识讲解", "start_anchor_ids": ["E2"]}]
    chapter = flow.assign({"chapters": plans})[0]

    drafts = asyncio.run(flow.writing([chapter], "导览", WRITING_STRATEGY))
    assert [draft["chapter_id"] for draft in drafts] == ["C1"]
    assert len(model.bodies) == 1
    batch = model.bodies[0]
    assert batch["context"] == [{"chapter_id": "C1", "range_index": 1, "text": "另一章的内容"}]
    chapter_body, = batch["chapters"]
    first, second = chapter_body["material_ranges"]
    assert chapter_body["writing_mode"] == "知识讲解"
    assert "writing_mode" not in first and "writing_mode" not in second
    assert all("context" not in material for material in (chapter_body, first, second))
    assert "primary" not in first and second["primary"] == "> [F1] 后次开头仍可见"
    assert first["facts"] and all(fact == {"text": "甲" * 10} for fact in first["facts"])
    assert second["facts"] and all(fact == {"text": "乙" * 10} for fact in second["facts"])
    for index, identifier, text in ((0, "E1", original_first), (1, "E4", original_second)):
        original_batches = [c for i, c in model.extracts if i == index and "primary" in c]
        assert len(original_batches) > 1
        assert "".join(item["text"] for c in original_batches for item in c["primary"] if item["id"] == identifier) == text
        assert any(i == index and "facts" in c for i, c in model.extracts)
        assert all({item["id"] for item in c["context"]} == ({"E2"} if index else set()) for c in original_batches)
    assert all("range_index" not in c for _, c in model.extracts)
    assert drafts[0]["issues"][0]["evidence_ids"] == ["E3"]
    issues = asyncio.run(flow.source_issues([chapter], drafts))
    assert [(issue["quote"], issue["evidence_ids"]) for issue in issues] == [("后次开头仍可见", ["crossing"])]
    assert [repair["evidence_ids"] for repair in model.repairs] == [["E3"]]
    calls = model.calls
    assert asyncio.run(flow.writing([chapter], "导览", WRITING_STRATEGY)) == drafts and model.calls == calls
