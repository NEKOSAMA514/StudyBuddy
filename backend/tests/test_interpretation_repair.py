from copy import deepcopy
from types import SimpleNamespace
import asyncio
import pytest
from app.analysis.visual_pass import illustrate_note
from tests.test_interpretation_visuals import BODY, FIGURE, FIRST, SECOND

def execute(first):
    class Model:
        settings = SimpleNamespace(llm_input_text_limit=30000, llm_section_concurrency=1)
        def __init__(self):
            self.calls=[]
        def check_stop(self):
            pass
        def input_characters(self, op, payload):
            return 100
        async def generate(self, op, payload, validate):
            self.calls.append(op)
            if op=="visuals":
                assert len(self.calls)==1 and "unsupported_relations" not in payload
                return validate({"visuals":[deepcopy(FIGURE)]})
            assert "unsupported_relations" not in payload and "finished_markdown" not in payload
            assert payload["reader_prose"] == BODY
            candidate, = payload["figures"]
            assert candidate["id"] == "F1" and candidate["kind"] == "interpretation"
            assert all(edge["evidence"] in payload["contexts"][ref]
                       for edge in candidate["edges"] for ref in edge["context_refs"])
            if first is None:
                raise TimeoutError()
            flags=first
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

@pytest.mark.parametrize("flags", [None,(True,False),(False,False)])
def test_rejected_or_unreviewed_diagrams_do_not_spend_a_second_drawing(flags):
    figures,calls=execute(flags)
    assert calls==["visuals","visuals_verify"] and not figures
