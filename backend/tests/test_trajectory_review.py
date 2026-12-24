"""New trajectories must prove both their reading value and the ordering of every point."""
import asyncio
from copy import deepcopy

import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_pass import illustrate_note
from .test_trajectory_visuals import trajectory, ANCHOR, SOURCES
from .test_visual_editorial_gate import Reviewer


@pytest.mark.parametrize("mode", ["process", "trend"])
@pytest.mark.parametrize("outcome", ["show", "text", "misattribution", "incomplete"])
def test_production_generation_and_reload_preserve_only_supported_trajectory(mode, outcome):
    fig = trajectory(mode=mode)
    inputs = [{"id": f"u{i}", "text": s} for i,s in enumerate(SOURCES)]
    note = {"complete": True, "chapters": [{"chapter_id": "C1", "markdown": ANCHOR,
                                           "source_ids": [r["id"] for r in inputs]}]}
    calls = []
    class Model(Reviewer):
        def check_stop(self):
            pass
        async def generate(self, operation, payload, validate):
            calls.append(operation)
            if operation == "visuals":
                return validate({"visuals": [deepcopy(fig)]})
            card, = payload["figures"]
            assert card["mode"] == mode and card["axis"] == fig["axis"]
            assert [payload["contexts"][r] for r in card["context_refs"]] == SOURCES
            assert card["points"][-1]["status"] == "goal"
            checks = [{"id": p["id"], "supported": True} for p in card["points"]]
            assert payload["required_fact_ids"] == {"F1": [p["id"] for p in card["points"]]}
            if outcome == "misattribution":
                checks[-1]["supported"] = False
            elif outcome == "incomplete":
                checks.pop(1)
            prose_ref = next(k for k, quote in payload["prose_refs"].items() if quote == ANCHOR)
            mark_refs = payload["rendering"]["F1"]["mark_refs"]
            marks = [next(k for k, text in mark_refs.items() if text == point["label"]) for point in fig["points"][:2]]
            comparison = {"prose_refs":[prose_ref], "prose_actions":["read"] if outcome == "text" else ["read", "align"],
                          "prose_task":"Read the account and align the pivotal events.", "diagram_actions":["read"],
                          "diagram_refs":marks, "encoding":"phase" if mode == "process" else "state",
                          "diagram_task":"See the first two events together along the trajectory.",
                          "complete":True, "extra_effort":False, "misleading":False}
            return validate({"editorial": [{"id":"F1", "plain_answer":"The trajectory distinguishes the observed events and the aspiration.",
                                            "comparison":comparison}], "reviews": checks})
    model = Model(None)
    from types import SimpleNamespace
    model.settings = SimpleNamespace(llm_input_text_limit=20000, llm_section_concurrency=1)
    output = asyncio.run(illustrate_note(note, inputs, "document", model, {}))
    assert calls == ["visuals", "visuals_verify"]
    assert note["chapters"][0] == {"chapter_id": "C1", "markdown": ANCHOR, "source_ids": [r["id"] for r in inputs]}
    saved = output["chapters"][0].get("visuals", [])
    assert saved == ([fig] if outcome == "show" else [])
    assert checked_visuals(saved, ANCHOR, SOURCES) == saved
