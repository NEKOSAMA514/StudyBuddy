import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_material import visual_jobs
from app.analysis.visual_pass import _candidate_feedback, _candidate_result, illustrate_note
from app.documents.model import DocumentModelClient
from app.videos.model import ModelClient


FIRST = "The editor says that not knowing what will happen keeps readers curious."
SECOND = "Readers who are curious often return for the next instalment, but not always."
ANCHOR = "Uncertainty can encourage readers to return without guaranteeing it."
FIGURE = {"kind": "interpretation", "question": "Why might readers return?", "anchor": ANCHOR,
          "nodes": ["Unknown outcome", "Curiosity", "Return"], "edges": [
              {"source": "Unknown outcome", "target": "Curiosity", "label": "editor says sustains", "evidence": FIRST},
              {"source": "Curiosity", "target": "Return", "label": "often associated with", "evidence": SECOND}]}
FLOW = {"kind": "flow", "question": "What order does it follow?",
        "anchor": "The sequence is fixed.", "stages": ["Collect", "Review", "Publish"],
        "evidence": "Collect -> Review -> Publish."}
SOURCES = [FIRST, SECOND, FLOW["evidence"]]
BODY = ANCHOR + "\n\n" + FLOW["anchor"]


def test_different_original_quotes_are_per_edge_not_combined():
    raw = deepcopy(FIGURE)
    raw["edges"][0]["source_ref"] = "R1"
    raw["edges"][1]["source_ref"] = "R2"
    assert _candidate_result([raw], BODY, SOURCES) == ([FIGURE], False)
    assert "evidence" not in FIGURE
    assert checked_visuals([FIGURE], BODY, SOURCES) == [FIGURE]
    raw["edges"][1]["source_ref"] = "R1"
    assert _candidate_result([raw], BODY, SOURCES) == ([], True)


def test_fabricated_or_unowned_quote_never_reaches_review():
    raw = deepcopy(FIGURE)
    raw["edges"][1]["evidence"] = FIRST + " " + SECOND
    assert _candidate_result([raw], BODY, SOURCES) == ([], True)
    assert not checked_visuals([FIGURE], BODY, [FIRST])


def test_disconnected_interpretation_reports_clusters_and_nonliteral_edge_before_retry():
    raw = deepcopy(FIGURE)
    raw["nodes"].extend(["Plan", "Agreement"])
    raw["edges"].append({"source": "Plan", "target": "Agreement", "label": "led to",
                         "source_ref": "R3", "evidence": "The agreement was signed."})
    source = "The plan was reviewed and the contract was signed."
    sources = [FIRST, SECOND, source]
    feedback = _candidate_feedback([raw], BODY, sources)
    assert "2个互不连通" in feedback
    assert "第3边 evidence 不是对应 R 的逐字原文" in feedback
    assert "不添加桥边" in feedback
    assert "source_ref" in feedback
    assert _candidate_result([raw], BODY, sources) == ([], True)
    # Choose one connected question and cite the short full source rather than retyping it.
    raw["nodes"] = ["Plan", "Agreement"]
    raw["edges"] = [raw["edges"][-1]]
    raw["edges"][0].pop("evidence")
    raw["question"] = "How was the agreement reached?"
    assert not _candidate_feedback([raw], BODY, sources)
    figures, invalid = _candidate_result([raw], BODY, sources)
    assert not invalid and len(figures) == 1
    assert figures[0]["edges"][0]["evidence"] == source


@pytest.mark.parametrize("reply,keep", [
    ([{"id": "F1E1", "supported": True}, {"id": "F1E2", "supported": True}], True),
    ([{"id": "F1E1", "supported": True}, {"id": "F1E2", "supported": False}], False),
    ([{"id": "F1E1", "supported": True}], False),
    ([{"id": "F1E1", "supported": True}, {"id": "F1E1", "supported": True}], False),
    ([{"id": "F1E1", "supported": True}, {"id": "F1E2", "supported": "true"}], False),
    (None, False),
])
def test_only_independent_complete_acceptance_persists_figure(reply, keep):
    class FakeModel:
        settings = SimpleNamespace(llm_input_text_limit=25000, llm_section_concurrency=1)
        calls = []
        def check_stop(self):
            pass
        def input_characters(self, operation, payload):
            return 100
        async def generate(self, operation, payload, validate):
            self.calls.append(operation)
            if operation == "visuals":
                return validate({"visuals": [FIGURE, FLOW]})
            assert operation == "visuals_verify"
            assert "finished_markdown" not in payload
            assert payload["reader_prose"] == BODY
            pair, flow = payload["figures"]
            assert pair["id"] == "F1" and pair["kind"] == "interpretation"
            assert flow == {"id": "F2", "kind": "flow", "question": FLOW["question"],
                            "anchor": FLOW["anchor"], "stages": FLOW["stages"]}
            assert BODY not in payload["contexts"].values()
            for edge in pair["edges"]:
                assert all(edge["evidence"] in payload["contexts"][i] for i in edge["context_refs"])
            if reply is None:
                raise TimeoutError()
            from .visual_review_fakes import observed_review
            return validate(observed_review({"reviews": reply, "editorial": [
                {"id": "F1", "plain_answer": ANCHOR, "verdict": "diagram_clearer"},
                {"id": "F2", "plain_answer": "Collect, then review, then publish.", "verdict": "diagram_clearer"},
            ]}, payload))

    note = {"complete": True, "chapters": [{"chapter_id": "C1", "markdown": BODY, "source_ids": ["u1", "u2", "u3"]}]}
    records = [{"id": f"u{i+1}", "text": text} for i, text in enumerate(SOURCES)]
    model = FakeModel()
    output = asyncio.run(illustrate_note(note, records, "document", model, {}))
    assert model.calls == ["visuals", "visuals_verify"]
    assert output["chapters"][0]["markdown"] == BODY
    if keep:
        assert output["chapters"][0]["visuals"] == [FIGURE, FLOW]
    elif reply == [{"id": "F1E1", "supported": True}, {"id": "F1E2", "supported": False}]:
        # A complete, valid independent review can reject one diagram while retaining another.
        assert output["chapters"][0]["visuals"] == [FLOW]
    else:
        # Missing/duplicate/ill-typed verdicts or timeout invalidate the shared review.
        # Neither a graph nor a flow can fall back to unreviewed.
        assert "visuals" not in output["chapters"][0]
    assert "visuals" not in note["chapters"][0]


@pytest.mark.parametrize("client", [DocumentModelClient, ModelClient])
def test_review_uses_independent_messages_and_schema(client):
    model = object.__new__(client)
    messages = model.messages("visuals_verify", {"chapter_id": "C1", "figures": []})
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "supported" in messages[0]["content"]
    assert "reader_prose" in messages[0]["content"] and "plain_answer" in messages[0]["content"]
    schema = client.schemas["visuals_verify"]
    decision = {"id": "F1", "plain_answer": ANCHOR, "verdict": "text_clearer"}
    assert schema.model_validate({"reviews": [{"id": "F1E1", "supported": False}], "editorial": [decision]})
    assert schema.model_validate({"reviews": [], "editorial": [decision]})
