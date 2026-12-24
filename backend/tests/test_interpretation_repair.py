from copy import deepcopy
from types import SimpleNamespace
import asyncio
import pytest
from app.analysis.visual_pass import illustrate_note, visual_messages
from tests.test_interpretation_visuals import BODY, FIGURE, FIRST, SECOND

def execute(revision, *, first=(True, False), verify_new=True, too_large=False):
    class Model:
        settings = SimpleNamespace(llm_input_text_limit=30000, llm_section_concurrency=1)
        def __init__(self):
            self.calls=[]
        def check_stop(self):
            pass
        def input_characters(self, op, payload):
            return 40000 if too_large and "unsupported_relations" in payload else 100
        async def generate(self, op, payload, validate):
            self.calls.append(op)
            if op=="visuals":
                if len(self.calls)==1:
                    assert "unsupported_relations" not in payload
                    return validate({"visuals":[deepcopy(FIGURE)]})
                assert payload["unsupported_relations"]==[FIGURE["edges"][1]]
                assert "unsupported_relations" in visual_messages(payload)[0]["content"]
                return validate({"visuals":deepcopy(revision)})
            assert "unsupported_relations" not in payload and "finished_markdown" not in payload
            assert payload["reader_prose"] == BODY
            candidate, = payload["figures"]
            assert candidate["id"] == "F1" and candidate["kind"] == "interpretation"
            assert all(edge["evidence"] in payload["contexts"][ref]
                       for edge in candidate["edges"] for ref in edge["context_refs"])
            if first is None:
                raise TimeoutError()
            flags=first if len(self.calls)==2 else [verify_new]*len(payload["figures"][0]["edges"])
            from .visual_review_fakes import observed_review
            return validate(observed_review({"reviews":[{"id":edge["id"],"supported":flag}
                    for edge,flag in zip(payload["figures"][0]["edges"], flags,strict=True)],
                "editorial": [{"id": candidate["id"],
                               "plain_answer": "Uncertainty can encourage curiosity and return.",
                               "verdict": "diagram_clearer"}]}, payload))
    model=Model()
    original={"complete":True,"chapters":[{"chapter_id":"1","markdown":BODY,"source_ids":["a","b"]}]}
    sources=[{"id":"a","text":FIRST},{"id":"b","text":SECOND}]
    result=asyncio.run(illustrate_note(original,sources,"document",model,{}))
    assert result["chapters"][0]["markdown"]==BODY
    return result["chapters"][0].get("visuals", []), model.calls

def revised():
    item=deepcopy(FIGURE)
    item["edges"][1]["label"]="may encourage"
    return item

@pytest.mark.parametrize("approved",[True,False])
def test_partial_rejection_allows_one_new_independently_verified_interpretation(approved):
    new=revised()
    figures,calls=execute([new],verify_new=approved)
    assert calls==["visuals","visuals_verify","visuals","visuals_verify"]
    assert figures==([new] if approved else [])

@pytest.mark.parametrize("flags,large",[(None,False),((False,False),False),((True,False),True)])
def test_no_extra_call_for_verifier_failure_all_false_or_input_budget(flags,large):
    figures,calls=execute([revised()],first=flags,too_large=large)
    assert calls==["visuals","visuals_verify"] and not figures

def test_unchanged_rejected_edge_is_not_resubmitted_for_another_verdict():
    figures,calls=execute([FIGURE])
    assert not figures and calls==["visuals","visuals_verify","visuals"]

def test_cannot_bypass_review_by_switching_the_second_draft_to_a_literal_graph():
    figure=deepcopy(FIGURE)
    figure.update(kind="graph",nodes=["Readers","curious"],edges=[
        {"source":"Readers","target":"curious","label":"who are","evidence":SECOND}],evidence=SECOND)
    figures,calls=execute([figure])
    assert not figures and calls==["visuals","visuals_verify","visuals"]
