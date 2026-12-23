"""Visual suggestions travel with normal generation; the body remains authoritative."""
import asyncio
import json

import httpx
import pytest

from app.analysis.markdown import parse_chapters
from app.documents.concise import ConciseDocumentGeneration
from app.documents.model import DocumentModelClient
from app.documents.tasks import preview, task_config
from app.videos.concise import ConciseVideoGeneration
from app.videos.detailed import DetailedVideoGeneration
from app.videos.model import ModelClient
from app.videos.notes import notes_markdown, notes_text
from .fakes import WRITING_STRATEGY
from .test_document_notes import document_models, upload, start
from .test_note_styles import concise_calls, material, settings

SOURCE = "Value assignment copies the current value; reference assignment points to the same object."
ANCHOR = "Reference assignment points to the same object."
FIGURE = {
    "kind": "compare", "anchor": ANCHOR, "evidence": SOURCE, "question": "What changes on assignment?",
    "cases": [
        {"label": "Value", "subject": "destination", "target": "value", "relation": "copies"},
        {"label": "Reference", "subject": "destination", "target": "object", "relation": "points"},
    ],
}


def suggestions(case):
    if case == "none":
        return None
    if case == "invalid":
        return {"bad": True}
    if case == "ungrounded":
        return [{**FIGURE, "evidence": "A different source was used."}]
    return [FIGURE, {**FIGURE, "anchor": "A nonexistent location."}]


def assert_visuals(chapter, case):
    assert ANCHOR in chapter["markdown"]
    if case == "grounded":
        assert chapter["visuals"] == [FIGURE]
    else:
        assert "visuals" not in chapter


@pytest.mark.parametrize("case", ["grounded", "none", "ungrounded", "invalid"])
@pytest.mark.parametrize("kind", ["video", "document"])
def test_inline_visuals_in_concise_generation(tmp_path, concise_calls, case, kind):
    def hook(payload, value):
        visual = suggestions(case)
        value["markdown"] = value["markdown"].split("\n\n", 1)[0] + "\n\n" + ANCHOR
        if visual is not None:
            value["visuals"] = visual
        return value
    concise_calls.hook = hook

    async def run():
        if kind == "video":
            model = ModelClient(settings())
            async with model:
                evidence = [{"id": "raw", "kind": "speech", "text": SOURCE, "start_seconds": 0, "end_seconds": 5}]
                flow = ConciseVideoGeneration("visual", model, model.settings, tmp_path, evidence, 5,
                    asyncio.Event(), lambda: None, lambda _: None, lambda _: None, "Lesson")
                result = await flow.run()
            for export in (notes_text, notes_markdown):
                assert ANCHOR in export("Lesson", 5, result)
                assert FIGURE["question"] not in export("Lesson", 5, result)
        else:
            source = material(SOURCE)
            async with DocumentModelClient(settings()) as model:
                config = task_config(model.settings, "Lesson", preview(source, model.settings, "Lesson"))
                flow = ConciseDocumentGeneration("visual", tmp_path, config, source, model, asyncio.Event(),
                    lambda: None, lambda *args: None, lambda _: None)
                result = await flow.run()
        assert result["complete"]
        assert_visuals(result["chapters"][0], case)
        assert len(concise_calls) == 1
        assert "visuals" in concise_calls[0][0]["messages"][0]["content"]
    asyncio.run(run())


def detailed_body(identifier, case):
    result = f"<!-- chapter:{identifier} -->\n<!-- summary:Summary -->\n\n{ANCHOR}"
    if case != "none":
        raw = "[not valid JSON" if case == "invalid" else json.dumps(suggestions(case), ensure_ascii=False)
        result += f"\n\n<!-- visuals:{raw} -->"
    return result


@pytest.mark.parametrize("case", ["grounded", "none", "ungrounded", "invalid"])
def test_inline_visuals_in_detailed_video(tmp_path, monkeypatch, case):
    model = ModelClient(settings())
    evidence = [{"id": "raw", "kind": "speech", "text": SOURCE, "start_seconds": 0, "end_seconds": 5}]
    flow = DetailedVideoGeneration("visual", model, model.settings, tmp_path, evidence, 5,
        asyncio.Event(), lambda: None, lambda _: None, {})
    chapter = {"chapter_id": "C1", "title": "Assignments", "core_question": "What changes?", "topics": ["assignments"],
               "primary": flow.evidence, "context": [], "time_ranges": [{"start_seconds": 0, "end_seconds": 5}],
               "start_seconds": 0, "end_seconds": 5, "previous_chapter_outline": {}}
    calls = []
    async def request(messages, **kwargs):
        calls.append(messages)
        return detailed_body("C1", case)
    monkeypatch.setattr(model, "request", request)
    drafts = asyncio.run(flow.writing([chapter], "Summary", WRITING_STRATEGY))
    result = flow.assemble([chapter], drafts, [])
    assert_visuals(result[0], case)
    assert len(calls) == 1
    assert "<!-- visuals:" in calls[0][0]["content"]
    assert flow.assemble([chapter], asyncio.run(flow.writing([chapter], "Summary", WRITING_STRATEGY)), []) == result
    assert len(calls) == 1


@pytest.mark.parametrize("case", ["grounded", "none", "ungrounded", "invalid"])
def test_inline_visuals_in_detailed_document_api(client, app, document_models, case):
    def hook(request, payload):
        if "chapters" not in payload:
            return None
        assert "<!-- visuals:" in json.loads(request.content)["messages"][0]["content"]
        content = "\n\n".join(detailed_body(chapter["chapter_id"], case) for chapter in payload["chapters"])
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})
    document_models.hook = hook
    document = upload(client, raw=SOURCE.encode())
    identifier = start(client, document)
    app.state.document_pipeline.run(identifier)
    result = client.get(f"/api/v1/document-analyses/{identifier}").json()
    assert result["complete"], result
    assert_visuals(result["chapters"][0], case)
    assert sum("chapters" in payload for _, payload in document_models) == 1
    for format in ("md", "txt"):
        exported = client.get(f"/api/v1/document-analyses/{identifier}/notes?format={format}").text
        assert ANCHOR in exported and FIGURE["question"] not in exported


def test_detailed_marker_is_optional_data_and_invalid_json_does_not_affect_following_chapter():
    text = detailed_body("C1", "invalid") + "\n\n" + detailed_body("C2", "grounded")
    first, second = parse_chapters(text)["chapters"]
    assert first["markdown"] == second["markdown"] == ANCHOR
    assert "visuals" not in first
    assert second["visuals"][0] == FIGURE


def test_rearrangement_keeps_only_figures_from_retained_section():
    from app.videos.concise_arrangement import assemble, section_catalog
    original = {"chapter_id": "S1", "title": "Assignments", "evidence_ids": ["raw"], "time_anchor_ids": ["raw", "raw"],
                "markdown": f"## Retained [00:00](#video-time-0)\n\n{ANCHOR}\n\n## Removed [00:00](#video-time-0)\n\nUnused",
                "visuals": [FIGURE]}
    evidence = {"raw": {"id": "raw", "kind": "speech", "start_seconds": 0, "end_seconds": 5, "text": SOURCE}}
    catalog = section_catalog([original], evidence)
    plan = {"title": "Assignments", "groups": [{"title": "Retained", "sections": ["S1.1"]}], "omitted": ["S1.2"]}
    _, (result,) = assemble(plan, catalog)
    assert result["visuals"] == [FIGURE]
    stale = {**original, "visuals": [{**FIGURE, "evidence": "A forged source quote."}]}
    stale_catalog = section_catalog([stale], evidence)
    _, (result,) = assemble(plan, stale_catalog)
    assert "visuals" not in result
    plan["groups"][0]["sections"], plan["omitted"] = ["S1.2"], ["S1.1"]
    _, (result,) = assemble(plan, catalog)
    assert "visuals" not in result


def test_marker_caps_repeated_arrays_and_ignores_deeply_nested_json():
    valid = json.dumps([FIGURE, FIGURE, FIGURE])
    deeply_nested = "[" * 1500 + "]" * 1500
    text = (detailed_body("C1", "none") +
            f"\n\n<!-- visuals:{valid} -->\n\n<!-- visuals:{deeply_nested} -->\n\n<!-- visuals:{valid} -->")
    chapter, = parse_chapters(text)["chapters"]
    assert chapter["markdown"] == ANCHOR
    assert len(chapter["visuals"]) == 2


@pytest.mark.parametrize("second_kind,gap,accepted", [("speech", 0.1, True), ("frame", 0.1, False),
                                                     ("speech", 10.0, False)])
def test_detailed_visual_can_quote_original_adjacent_speech_in_one_material_group(tmp_path, second_kind, gap, accepted):
    model = ModelClient(settings())
    first, second = "甲端收到消息后转交。", "乙端收到消息后自行处理。"
    records = [{"id": "one", "kind": "speech", "text": first, "start_seconds": 0.0, "end_seconds": 2.0},
               {"id": "two", "kind": second_kind, "text": second, "start_seconds": 2+gap, "end_seconds": 4+gap}]
    flow = DetailedVideoGeneration("visual", model, model.settings, tmp_path, records, 18,
        asyncio.Event(), lambda: None, lambda _: None, {})
    chapter = {"chapter_id":"C1","title":"Messages","primary":flow.evidence,"context":[],
               "time_ranges":[{"start_seconds":0.0,"end_seconds":18.0}]}
    figure = {**FIGURE,"evidence":first+" "+second}
    record, = flow.assemble([chapter], [{"chapter_id":"C1","markdown":ANCHOR,"visuals":[figure]}], [])
    if accepted:
        assert record["visuals"] == [{**FIGURE, "evidence":first+"\n"+second}]
    else:
        assert "visuals" not in record
