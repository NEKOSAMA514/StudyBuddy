"""The finished note may supply a citation without a duplicate source transcript."""
from types import SimpleNamespace
import asyncio

from app.analysis.visual_material import VisualJob
from app.analysis.visual_pass import _candidate_result, _resolve_source_refs, _review_reading_value, visual_payload


BODY = "On the laptop localhost returns to the laptop; on the phone localhost returns to the phone."
MATERIAL = "Every client uses its own loopback address. Neither device sends traffic to the other device."
CASES = [{"label": key, "subject": key, "relation": "returns to", "target": key} for key in ("laptop", "phone")]
COMP = {"kind": "compare", "question": "Where does the address go?", "anchor": BODY, "cases": CASES, "evidence": BODY}


def test_unspecified_new_quote_can_resolve_solely_to_the_present_note():
    expected = {**COMP, "evidence_source": "note"}
    assert _candidate_result([COMP], BODY, [MATERIAL]) == ([expected], False)
    assert _candidate_result([expected], BODY, []) == ([expected], False)
    # Same quote, now explicitly attributed to raw material: it must not auto-fallback to the note.
    assert _candidate_result([{**COMP, "evidence_source": "material"}], BODY, [MATERIAL]) == ([], True)
    assert _candidate_result([{**expected, "source_ref": "R1"}], BODY, [MATERIAL]) == ([], True)


def test_only_completed_note_prose_is_eligible_without_material():
    class Model:
        settings = SimpleNamespace(llm_input_text_limit=5000)
        def input_characters(self, _, payload): return 100
    job = VisualJob({"chapter_id":"C"}, BODY, ())
    assert visual_payload(job, Model())["finished_markdown"] == BODY
    assert visual_payload(job, Model())["sources"] == []


def test_formatting_anchor_or_wrong_source_reference_is_not_free_evidence():
    hidden = "Do not use this destination as evidence."
    md = BODY + "\n\n[Details](https://example.test/hidden-destination)"
    assert _candidate_result([{**COMP, "evidence":hidden, "evidence_source":"note"}],md,[MATERIAL]) == ([],True)
    assert not _resolve_source_refs([{**COMP, "source_ref":"R1"}], [MATERIAL], md)


def test_mixed_review_uses_each_edges_chosen_provenance_without_second_raw_match():
    second = "The phone does not send the request to the laptop."
    fig = {"kind":"interpretation", "question":"Who receives the request?", "anchor":BODY,
           "nodes":["laptop","phone","request"], "edges":[
               {"source":"request", "label":"returns to", "target":"laptop", "evidence":BODY, "evidence_source":"note"},
               {"source":"phone","label":"does not send to","target":"laptop","evidence":second}]}
    class Model:
        settings = SimpleNamespace(llm_input_text_limit=10000)
        def input_characters(self, _, payload): return 100
        async def generate(self, operation, payload, validate):
            group, = payload["figures"]; a,b = group["edges"]
            assert a["evidence_source"] == "note" and "evidence_source" not in b
            assert [payload["contexts"][k] for k in a["context_refs"]] == [BODY]
            assert [payload["contexts"][k] for k in b["context_refs"]] == [second]
            return validate({"editorial":[{"id":"F1","plain_answer":"The request stays local.","verdict":"diagram_clearer"}],
                             "reviews":[{"id":"F1E1","supported":True},{"id":"F1E2","supported":True}]})
    assert asyncio.run(_review_reading_value([fig],VisualJob({"chapter_id":"C"},BODY,(second,)),Model())) == [fig]


def test_other_visible_chapter_can_support_the_drawing_without_rebinding_its_anchor():
    here = "The next diagram traces localhost on two devices."
    job = VisualJob({"chapter_id": "C1"}, here, (MATERIAL,), note_passages=(here, BODY))
    class Model:
        settings = SimpleNamespace(llm_input_text_limit=5000)
        def input_characters(self, _, payload): return 100
    payload = visual_payload(job, Model())
    assert payload["note_excerpts"] == [BODY] and payload["sources"] == [MATERIAL]
    fig = {**COMP, "anchor": here}
    assert _candidate_result([fig], here, [MATERIAL], job.note_passages) == (
        [{**fig, "evidence_source": "note"}], False)
    assert _candidate_result([fig], here, [MATERIAL], (here,)) == ([], True)


def test_long_question_correction_identifies_title_not_a_missing_note_citation():
    from app.analysis.visual_pass import _candidate_feedback
    question = "插入新结点 s 到 p 后面时，为什么必须先执行 `s->next = p->next;`？"
    fig = {**COMP, "question": question, "evidence_source": "note"}
    assert _candidate_result([fig], BODY, []) == ([], True)
    feedback = _candidate_feedback([fig], BODY, [])
    assert "question 太长" in feedback and "不删改已匹配证据" in feedback
