"""Optional figure requests run after finalized prose and fail open."""
import json

import httpx
import pytest

from app.analysis.content_types import CONTENT_TYPES
from app.analysis.markdown import parse_chapters
from app.videos.model import ModelClient
from app.videos.pipeline import Pipeline
from .conftest import upload as upload_video
from .fakes import FakeRecognizer, outline_result
from .test_document_notes import upload as upload_document

FLOW_SOURCE = "Collect data -> Validate data -> Publish report."
BARS_SOURCE = "A: 0 ms; B: 12.5 ms."
SOURCE = FLOW_SOURCE + " " + BARS_SOURCE
FLOW_ANCHOR = "All three steps form a continuous production process."
BARS_ANCHOR = "Method B takes 12.5 ms more than method A, which has no delay."
JOIN_ANCHOR = "Both paths converge in the holding pool before the final stage."
BODY = "\n\n".join((FLOW_ANCHOR, BARS_ANCHOR, JOIN_ANCHOR))
FLOW = {"kind": "flow", "question": "What is the order of operations?",
        "anchor": FLOW_ANCHOR, "evidence": FLOW_SOURCE,
        "stages": ["Collect data", "Validate data", "Publish report"]}
BARS = {"kind": "bars", "question": "How do the measurements compare?",
        "anchor": BARS_ANCHOR, "evidence": BARS_SOURCE, "unit": "ms",
        "series": [{"label":"A", "value":0}, {"label":"B", "value":12.5}]}
DRAWING = {"kind": "drawing", "question": "How does the process progress?",
           "anchor": FLOW_ANCHOR, "evidence_source": "note", "evidence": FLOW_ANCHOR,
           "svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><rect x="2" y="2" width="20" height="16" fill="#123456"/><path d="M22 10 L78 10" stroke="#123456"/><rect x="78" y="2" width="20" height="16" fill="#123456"/></svg>'}
SECOND_DRAWING = {**DRAWING, "question": "How do the measurements compare?",
                  "anchor": BARS_ANCHOR, "evidence": BARS_ANCHOR}
THIRD_DRAWING = {**DRAWING, "question": "Where do the paths meet?", "anchor": JOIN_ANCHOR, "evidence": JOIN_ANCHOR}
ANCHOR = "Reference assignment points to the same object."
FIGURE = {"kind":"compare", "anchor":ANCHOR, "question":"What changes on assignment?",
          "evidence":"Value assignment copies the value; reference assignment points to an object.",
          "cases":[{"label":"Value", "subject":"destination", "target":"value", "relation":"copies"},
                   {"label":"Reference", "subject":"destination", "target":"object", "relation":"points"}]}


def detailed_body(identifier, case):
    text = f"<!-- chapter:{identifier} -->\n<!-- summary:Summary -->\n\n{ANCHOR}"
    if case != "none":
        raw = "[not valid JSON" if case == "invalid" else json.dumps([FIGURE])
        text += f"\n\n<!-- visuals:{raw} -->"
    return text


class SourceRecognizer(FakeRecognizer):
    def transcribe(self, path):
        return [{"start_seconds": 0, "end_seconds": 1.5, "text": SOURCE}]

    def ocr(self, path):
        return SOURCE, 95


def install_model(monkeypatch, case, kind):
    calls = []
    type_name = next(iter(CONTENT_TYPES))

    async def respond(request):
        body = json.loads(request.content)
        payload = next(json.loads(m["content"]) for m in body["messages"]
                       if m["role"] == "user" and m["content"].startswith("{"))
        if "figures" in payload:
            pytest.fail("Production must not make a second paid review request")
        elif "finished_markdown" in payload:
            operation = "visuals"
            cid, = payload["finished_markdown"]
            drawing = {**DRAWING, "chapter_id": cid}
            second = {**SECOND_DRAWING, "chapter_id": cid}
            if case == "grounded":
                value = {"visuals": [drawing, second, {**THIRD_DRAWING, "chapter_id": cid}]}
            elif case == "compact":
                value = {"visuals": [{k:v for k,v in drawing.items() if k not in ("anchor", "evidence_source")}]}
            elif case == "wrong_source":
                value = {"visuals": [{**drawing, "evidence_source": "source"}]}
            elif case == "mixed":
                value = {"visuals": [drawing, {**second, "evidence": "Not in the note."}]}
            elif case == "legacy":
                value = {"visuals": [{**FLOW, "chapter_id": cid}]}
            elif case == "staged":
                value = {"visuals": [{k:v for k,v in drawing.items() if k != "svg"}]}
            elif case == "empty":
                value = {"visuals": []}
            elif case == "wrong_chapter":
                value = {"visuals": [{**drawing, "chapter_id": "unknown"}]}
            elif case == "ungrounded":
                value = {"visuals": [{**drawing, "evidence": "Not in the note."}]}
            elif case == "truncated":
                value = {"visuals": [{**drawing, "svg": drawing["svg"][:-6]}]}
            elif case == "provider_truncated":
                calls.append((operation, body, payload))
                return httpx.Response(200, json={"choices":[{"finish_reason":"length", "message":{"content":json.dumps({"visuals":[drawing]})}}]})
            elif case == "invalid":
                value = {"visuals": {"invalid": True}}
            else:
                calls.append((operation, body, payload))
                return httpx.Response(403, json={"error":{"message":"Access denied"}})
        elif "primary" in payload:
            operation = "concise"
            identifier = payload["primary"][0]["id"]
            value = {"content_type": type_name, "title": "Process",
                     "markdown": f"## Process [Source](#source-{identifier})\n\n" + BODY}
        elif "chapters" in payload:
            operation = "chapters"
            value = "\n\n".join(f"<!-- chapter:{c['chapter_id']} -->\n<!-- summary:Summary -->\n\n{BODY}"
                                for c in payload["chapters"])
        elif "anchors" in payload or "evidence" in payload:
            operation = "outline"
            if kind == "video":
                value = outline_result(payload["evidence"][0]["id"])
            else:
                value = {"content_type":type_name, "document_summary":"Summary", "chapters":[
                    {"title":"Process", "core_question":"How does this work?", "topics":["steps"],
                     "start_anchor_id":payload["anchors"][0]}]}
        elif "chapter" in payload:
            operation = "extract"
            value = {"facts":[{"text":SOURCE}], "issues":[]}
        elif "sections" in payload:
            operation = "concise_arrange"
            value = {"title":"Process", "groups":[{"title":"Process",
                      "sections":[s["id"] for s in payload["sections"]]}]}
        else:
            operation = "overview"
            value = {"title":"Process and measurements", "tags":["process"],
                     "overview_paragraphs":["An overview of the process."]}
        calls.append((operation, body, payload))
        content = value if isinstance(value, str) else json.dumps(value)
        return httpx.Response(200, json={"choices":[{"finish_reason":"stop", "message":{"content":content}}]})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    return calls


@pytest.mark.parametrize("case", ["grounded", "compact", "mixed", "staged", "empty", "legacy", "wrong_chapter",
                                  "wrong_source", "ungrounded", "truncated", "provider_truncated", "invalid", "provider_error"])
@pytest.mark.parametrize("style", ["concise", "detailed"])
@pytest.mark.parametrize("kind", ["document", "video"])
def test_figures_generated_after_completed_note_in_real_pipeline(
        client, app, monkeypatch, request, kind, style, case):
    calls = install_model(monkeypatch, case, kind)
    assert client.put("/api/v1/settings/model", json={"token":"fake-visual", "stream":False}).status_code == 200
    if kind == "document":
        resource = upload_document(client, raw=SOURCE.encode())
        response = client.post(f"/api/v1/documents/{resource['id']}/analyses", json={"note_style":style})
        assert response.status_code == 202, response.text
        identifier = response.json()["task_id"]
        app.state.document_pipeline.run(identifier)
        task_uri = f"/api/v1/document-tasks/{identifier}"
        result_uri = f"/api/v1/document-analyses/{identifier}"
    else:
        resource = upload_video(client, request.getfixturevalue("video_file"))
        response = client.post(f"/api/v1/videos/{resource['id']}/analyses", json={"note_style":style})
        assert response.status_code == 202, response.text
        identifier = response.json()["task_id"]
        Pipeline(app.state.pipeline.get_settings, app.state.sessions, app.state.diagnostics,
                 SourceRecognizer, ModelClient).run(identifier)
        task_uri = f"/api/v1/tasks/{identifier}"
        result_uri = f"/api/v1/analyses/{identifier}"
    task = client.get(task_uri).json()
    assert task["status"] == "succeeded", task
    result = client.get(result_uri).json()
    assert result["complete"] and result["note_style"] == style
    chapter, = result["chapters"]
    assert FLOW_ANCHOR in chapter["markdown"] and BARS_ANCHOR in chapter["markdown"]
    assert "<!-- visuals:" not in chapter["markdown"]
    if case in ("grounded", "compact", "mixed"):
        expected = [DRAWING, SECOND_DRAWING, THIRD_DRAWING] if case == "grounded" else [DRAWING]
        actual = chapter["visuals"]
        assert len(actual) == len(expected)
        for saved, desired in zip(actual, expected, strict=True):
            assert {k:saved[k] for k in desired if k != "svg"} == {k:v for k,v in desired.items() if k != "svg"}
            assert saved["svg"] == desired["svg"]
        # GET again exercises persisted figures rather than retaining generator state.
        assert client.get(result_uri).json()["chapters"][0]["visuals"] == actual
    else:
        assert "visuals" not in chapter

    operations = [op for op, _, _ in calls]
    first_visual = operations.index("visuals")
    assert "chapters" in operations[:first_visual] if style == "detailed" else "concise" in operations[:first_visual]
    assert operations[first_visual:] == ["visuals"]
    if style == "detailed":
        assert "overview" in operations[:first_visual]
    assert (task["request_count"] if kind == "document" else result["model_requests"]) == len(calls)
    for operation, body, payload in calls:
        system = body["messages"][0]["content"]
        if operation in ("concise", "chapters"):
            assert '"visuals"' not in system and "<!-- visuals:" not in system
        elif operation == "visuals":
            assert payload["visual_plan"] == "direct"
            assert set(payload) == {"finished_markdown", "visual_plan", "task"}
            from app.analysis.budgets import OUTPUT_TOKENS
            assert body["max_tokens"] == OUTPUT_TOKENS["overview"]
            assert list(payload["finished_markdown"]) == [chapter["chapter_id"]]
            body_text = payload["finished_markdown"][chapter["chapter_id"]]
            assert FLOW_ANCHOR in body_text and BARS_ANCHOR in body_text
            assert '"drawing"' in system
    for fmt in ("md", "txt"):
        exported = client.get(result_uri + "/notes", params={"format":fmt})
        assert exported.status_code == 200
        assert FLOW_ANCHOR in exported.text and BARS_ANCHOR in exported.text
        assert DRAWING["question"] not in exported.text and SECOND_DRAWING["question"] not in exported.text


def test_detailed_marker_is_optional_data_and_invalid_json_does_not_affect_following_chapter():
    text = detailed_body("C1", "invalid") + "\n\n" + detailed_body("C2", "grounded")
    first, second = parse_chapters(text)["chapters"]
    assert first["markdown"] == second["markdown"] == ANCHOR
    assert "visuals" not in first
    assert second["visuals"][0] == FIGURE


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
def test_legacy_visual_material_only_joins_original_adjacent_speech(second_kind, gap, accepted):
    from app.analysis.visual_material import visual_jobs
    first, second = "Host A receives and forwards messages.", "Host B receives and handles messages."
    records = [{"id":"one","kind":"speech","text":first,"start_seconds":0.0,"end_seconds":2.0},
               {"id":"two","kind":second_kind,"text":second,"start_seconds":2+gap,"end_seconds":4+gap}]
    chapter = {"chapter_id":"C1","title":"Messages","markdown":ANCHOR, "evidence_ids":["one","two"],
               "time_ranges":[{"start_seconds":0.0,"end_seconds":18.0}]}
    note = {"complete":True, "note_style":"detailed", "chapters":[chapter]}
    batch = visual_jobs(note, records, "video")
    job, = batch.jobs
    batch.apply(job, [{**FIGURE, "evidence":first+" "+second}])
    result, = batch.finish()["chapters"]
    if accepted:
        assert result["visuals"] == [{**FIGURE,"evidence":first+"\n"+second}]
    else:
        assert "visuals" not in result
    assert "visuals" not in chapter

def test_legacy_visual_material_arrangement_only_illustrates_retained_sections():
    from app.analysis.visual_material import visual_jobs
    from app.videos.concise_arrangement import assemble, section_catalog
    chapter = {"chapter_id": "S1", "title": "Assignments", "evidence_ids": ["raw"],
               "time_anchor_ids": ["raw", "raw"],
               "markdown": f"## Retained [00:00](#video-time-0)\n\n{FLOW_ANCHOR}\n\n"
                           f"## Removed [00:00](#video-time-0)\n\n{BARS_ANCHOR}"}
    evidence = {"raw":{"id":"raw", "kind":"speech", "start_seconds":0, "end_seconds":5, "text":SOURCE}}
    plan = {"title":"Process", "groups":[{"title":"Retained", "sections":["S1.1"]}], "omitted":["S1.2"]}
    _, chapters = assemble(plan, section_catalog([chapter], evidence))
    note = {"complete":True, "note_style":"concise", "source_chapters":[chapter],
            "chapters":chapters, "arrangement":plan, "arrangement_version":2}
    batch = visual_jobs(note, evidence, "video")
    job, = batch.jobs
    assert FLOW_ANCHOR in job.markdown and BARS_ANCHOR not in job.markdown
    batch.apply(job, [FLOW, BARS])
    result, = batch.finish()["chapters"]
    assert result["visuals"] == [FLOW]
    assert "visuals" not in chapter


def test_visual_source_reference_selects_only_a_sent_short_record_without_rewriting_evidence():
    from app.analysis.visual_pass import _resolve_source_refs
    sources = ["A complete original sentence.", "Another original statement.", "x" * 301]
    figure = {"kind":"compare","source_ref":"R2"}
    assert _resolve_source_refs([figure], sources) == [{"kind":"compare","evidence":sources[1]}]
    assert not _resolve_source_refs([{**figure,"evidence":sources[0]}, {**figure,"source_ref":"R3"},
                                     {**figure,"source_ref":"R4"}, {**figure,"source_ref":["R1","R2"]}], sources)
