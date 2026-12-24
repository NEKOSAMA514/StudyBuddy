import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_material import visual_jobs
from app.analysis.visual_pass import _candidate_result, illustrate_note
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
            pair, = payload["figures"]
            for edge in pair["edges"]:
                assert all(edge["evidence"] in payload["contexts"][i] for i in edge["context_refs"])
            if reply is None:
                raise TimeoutError()
            return validate({"reviews": reply})

    note = {"complete": True, "chapters": [{"chapter_id": "C1", "markdown": BODY, "source_ids": ["u1", "u2", "u3"]}]}
    records = [{"id": f"u{i+1}", "text": text} for i, text in enumerate(SOURCES)]
    model = FakeModel()
    output = asyncio.run(illustrate_note(note, records, "document", model, {}))
    assert model.calls == ["visuals", "visuals_verify"]
    assert output["chapters"][0]["markdown"] == BODY
    assert output["chapters"][0]["visuals"] == ([FIGURE, FLOW] if keep else [FLOW])
    assert "visuals" not in note["chapters"][0]


@pytest.mark.parametrize("client", [DocumentModelClient, ModelClient])
def test_review_uses_independent_messages_and_schema(client):
    model = object.__new__(client)
    messages = model.messages("visuals_verify", {"chapter_id": "C1", "figures": []})
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "supported" in messages[0]["content"]
    assert client.schemas["visuals_verify"].model_validate({"reviews": [{"id": "F1E1", "supported": False}]})
