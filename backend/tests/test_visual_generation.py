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
BODY = FLOW_ANCHOR + "\n\n" + BARS_ANCHOR
FLOW = {"kind": "flow", "question": "What is the order of operations?",
        "anchor": FLOW_ANCHOR, "evidence": FLOW_SOURCE,
        "stages": ["Collect data", "Validate data", "Publish report"]}
BARS = {"kind": "bars", "question": "How do the measurements compare?",
        "anchor": BARS_ANCHOR, "evidence": BARS_SOURCE, "unit": "ms",
        "series": [{"label":"A", "value":0}, {"label":"B", "value":12.5}]}
BARS_WITH_FOCUS = {**BARS, "focus":{"relation":"difference","labels":["B","A"],
                                   "value":12.5,"claim":BARS_ANCHOR}}
INTERPRETATION = {"kind": "interpretation", "question": "How does the process progress?", "anchor": FLOW_ANCHOR,
                  "nodes": ["Gathering", "Checking", "Release"], "edges": [
                      {"source": "Gathering", "target": "Checking", "label": "followed by", "evidence": "Collect data -> Validate data"},
                      {"source": "Checking", "target": "Release", "label": "followed by", "evidence": "Validate data -> Publish report."}]}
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
            operation = "visuals_verify"
            previous = sum(op == "visuals_verify" for op, _, _ in calls)
            if case == "mixed_incomplete_review" and previous:
                assert previous == 1
                assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "user"]
                prior = json.loads(body["messages"][2]["content"])
                assert [d["id"] for d in prior["editorial"]] == ["F1"]
                assert "visual_review_ids_must_match" in body["messages"][3]["content"]
            else:
                assert len(body["messages"]) == 2
            assert FLOW_ANCHOR in payload["reader_prose"] and BARS_ANCHOR in payload["reader_prose"]
            assert "finished_markdown" not in payload and "unsupported_relations" not in payload
            if case.startswith("interpretation"):
                figure, = payload["figures"]
                assert figure["id"] == "F1"
                assert figure["kind"] == "interpretation"
                assert figure["edges"][0]["id"] == "F1E1"
                assert all(edge["evidence"] in payload["contexts"][ref]
                           for edge in figure["edges"] for ref in edge["context_refs"])
                if case == "interpretation_provider_error":
                    calls.append((operation, body, payload))
                    return httpx.Response(403, json={"error":{"message":"Access denied"}})
                reviews = [{"id":"F1E1", "supported":True},
                           {"id":"F1E2", "supported":case == "interpretation"}]
            else:
                assert case in ("grounded", "staged", "corrected", "flow_text_clearer", "flow_provider_error",
                                "bars_text_clearer", "mixed_incomplete_review")
                flow, bars = payload["figures"]
                assert flow == {"id": "F1", "kind": "flow", "question": FLOW["question"],
                                "anchor": FLOW_ANCHOR, "stages": FLOW["stages"]}
                assert bars == {"id": "F2", "kind": "bars", "question": BARS["question"],
                                "anchor": BARS_ANCHOR, "unit": BARS["unit"], "series": BARS["series"]}
                assert payload["contexts"] == {}
                if case == "flow_provider_error":
                    calls.append((operation, body, payload))
                    return httpx.Response(403, json={"error":{"message":"Access denied"}})
                reviews = []
            decisions = [{
                "id": figure["id"], "plain_answer": "A concise independent answer.",
                "verdict": "text_clearer" if (case == "flow_text_clearer" and figure["kind"] == "flow"
                                               or case == "bars_text_clearer" and figure["kind"] == "bars")
                           else "diagram_clearer"} for figure in payload["figures"]]
            if case == "mixed_incomplete_review":
                decisions.pop()
            from .visual_review_fakes import observed_review
            value = observed_review({"reviews": reviews, "editorial": decisions}, payload)
        elif "finished_markdown" in payload:
            operation = "visuals"
            attempt = sum(op == "visuals" for op, _, _ in calls) + 1
            if case == "staged":
                plan = payload["visual_plan"]
                if plan == "discover":
                    value = {"visuals": [{"kind": f["kind"], "question": f["question"], "anchor": f["anchor"]}
                                         for f in (FLOW, BARS)]}
                else:
                    value = {"visuals": [FLOW if plan["kind"] == "flow" else BARS_WITH_FOCUS]}
            elif case in ("grounded", "flow_text_clearer", "flow_provider_error", "bars_text_clearer",
                        "mixed_incomplete_review") or case == "corrected" and attempt == 2:
                value = {"visuals": [FLOW, BARS_WITH_FOCUS]}
            elif case.startswith("interpretation"):
                value = {"visuals": [INTERPRETATION]}
            elif case == "empty":
                value = {"visuals": []}
            elif case == "replica":
                value = {"visuals": [BARS]}
            elif case in ("ungrounded", "corrected"):
                value = {"visuals": [{**FLOW, "evidence":"Not in the supplied material."}]}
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


@pytest.mark.parametrize("case", ["grounded", "staged", "empty", "replica", "ungrounded", "invalid", "corrected", "provider_error",
                                  "interpretation", "interpretation_rejected", "interpretation_provider_error",
                                  "flow_text_clearer", "flow_provider_error", "bars_text_clearer",
                                  "mixed_incomplete_review"])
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
    if case in ("grounded", "staged", "corrected"):
        assert chapter.get("visuals") == [FLOW, BARS], [(op, payload) for op, _, payload in calls]
    elif case == "interpretation":
        assert chapter.get("visuals") == [INTERPRETATION], [(op, payload) for op, _, payload in calls]
    elif case == "flow_text_clearer":
        # A separately approved useful chart survives another figure's normal omission.
        assert chapter.get("visuals") == [BARS]
    elif case == "bars_text_clearer":
        assert chapter.get("visuals") == [FLOW]
    else:
        assert "visuals" not in chapter

    operations = [op for op, _, _ in calls]
    first_visual = operations.index("visuals")
    assert "chapters" in operations[:first_visual] if style == "detailed" else "concise" in operations[:first_visual]
    expected_visuals = ["visuals"] * (2 if case in ("ungrounded", "invalid", "corrected") else 1)
    if case == "staged":
        expected_visuals += ["visuals", "visuals"]
    if case.startswith(("interpretation", "flow_")) or case in (
            "grounded", "staged", "corrected", "bars_text_clearer", "mixed_incomplete_review"):
        expected_visuals += ["visuals_verify"]
    if case == "mixed_incomplete_review":
        # One schema correction is allowed; a second incomplete verdict approves nothing.
        expected_visuals += ["visuals_verify"]
    if case == "interpretation_rejected":
        # Partial denial warrants one redraw, but the provider repeats exactly
        # the rejected relation, so no second verification or diagram is allowed.
        expected_visuals = ["visuals", "visuals_verify", "visuals"]
    assert operations[first_visual:] == expected_visuals
    if style == "detailed":
        assert "overview" in operations[:first_visual]
    assert (task["request_count"] if kind == "document" else result["model_requests"]) == len(calls)
    for operation, body, payload in calls:
        system = body["messages"][0]["content"]
        if operation in ("concise", "chapters"):
            assert '"visuals"' not in system and "<!-- visuals:" not in system
        elif operation == "visuals":
            keys = {"chapter_id", "finished_markdown", "sources", "placements"}
            if "note_excerpts" in payload:
                from app.analysis.inline_visuals import note_evidence_passages
                from app.analysis.visual_material import note_metadata_passages
                visible = set(note_metadata_passages(result))
                for c in result["chapters"]:
                    visible.update(note_evidence_passages(c["markdown"]))
                assert 1 <= len(payload["note_excerpts"]) <= 3
                assert all(excerpt in visible for excerpt in payload["note_excerpts"])
                keys.add("note_excerpts")
            if "unsupported_relations" in payload:
                assert case == "interpretation_rejected"
                assert payload["unsupported_relations"] == [INTERPRETATION["edges"][1]]
                keys.add("unsupported_relations")
            else:
                keys.add("visual_plan")
                if isinstance(payload["visual_plan"], dict):
                    keys.add("note_refs")
                    assert case == "staged"
                    assert f'kind:"{payload["visual_plan"]["kind"]}"' in system
                    other = "bars" if payload["visual_plan"]["kind"] == "flow" else "flow"
                    assert f'kind:"{other}"' not in system
                else:
                    assert payload["visual_plan"] == "discover"
                    assert "不写图的字段" in system
            assert set(payload) == keys
            assert 1 <= len(payload["placements"]) <= 8
            assert all(payload["finished_markdown"].count(a) == 1 for a in payload["placements"].values())
            assert payload["chapter_id"] == chapter["chapter_id"]
            assert FLOW_ANCHOR in payload["finished_markdown"] and BARS_ANCHOR in payload["finished_markdown"]
            assert all(s["id"] == f"R{i+1}" for i, s in enumerate(payload["sources"]))
            texts = " ".join(s["text"] for s in payload["sources"])
            assert FLOW_SOURCE in texts and BARS_SOURCE in texts
            if "unsupported_relations" in payload:
                assert '"flow"' in system and '"bars"' in system
    for fmt in ("md", "txt"):
        exported = client.get(result_uri + "/notes", params={"format":fmt})
        assert exported.status_code == 200
        assert FLOW_ANCHOR in exported.text and BARS_ANCHOR in exported.text
        assert FLOW["question"] not in exported.text and BARS["question"] not in exported.text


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
def test_visual_material_only_joins_original_adjacent_speech(second_kind, gap, accepted):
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

def test_visual_material_arrangement_only_illustrates_retained_sections():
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
