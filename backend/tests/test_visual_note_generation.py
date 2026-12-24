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


def test_numbered_note_reference_is_exact_and_cannot_override_provenance():
    from app.analysis.visual_pass import _note_refs
    refs = _note_refs({"finished_markdown": BODY, "sources": [MATERIAL]})
    assert refs == {"N1": BODY}
    suggestion = {k: v for k, v in COMP.items() if k != "evidence"}
    suggestion["note_ref"] = "N1"
    assert _candidate_result([suggestion], BODY, [MATERIAL], note_refs=refs) == (
        [{**COMP, "evidence_source": "note"}], False)
    for invalid in ({"note_ref": "N2"}, {"source_ref": "R1"}, {"evidence": BODY}, {"evidence_source": "material"}):
        assert _candidate_result([{**suggestion, **invalid}], BODY, [MATERIAL], note_refs=refs) == ([], True)
    assert _candidate_result([suggestion], BODY, [MATERIAL], note_refs={"N1": "An invented note."}) == ([], True)


def test_numbered_note_refs_recover_independent_edge_quotes_without_joining():
    first = "The council may approve a request under the stated condition."
    second = "The court independently examines unresolved objections."
    markdown = first + "\n\n" + second
    from app.analysis.visual_pass import _note_refs
    refs = _note_refs({"finished_markdown": markdown})
    first_ref = next(k for k,v in refs.items() if v == first)
    second_ref = next(k for k,v in refs.items() if v == second)
    suggested = {"kind":"interpretation", "question":"Who makes these decisions?", "anchor":first,
                 "nodes":["Council", "Court", "Request"], "edges":[
                     {"source":"Council", "target":"Request", "label":"may approve", "note_ref":first_ref},
                     {"source":"Court", "target":"Request", "label":"examines objections", "note_ref":[first_ref, second_ref]}]}
    resolved, = _resolve_source_refs([suggested], [], markdown, note_refs=refs)
    assert resolved["edges"][0]["evidence"] == first
    assert resolved["edges"][1]["evidence"] == [first, second]
    assert all(e["evidence_source"] == "note" for e in resolved["edges"])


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
            from .visual_review_fakes import observed_review
            return validate(observed_review({"editorial":[{"id":"F1","plain_answer":"The request stays local.","verdict":"diagram_clearer"}],
                             "reviews":[{"id":"F1E1","supported":True},{"id":"F1E2","supported":True}]}, payload))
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


def test_disjoint_interpretation_quote_review_receives_each_original_and_context():
    one, two = "Search may enable Cache.", "Cache applies only to local traffic."
    md = BODY + "\n\n" + one + "\n\nOther content.\n\n" + two
    fig = {"kind":"interpretation","question":"When can cache help?","anchor":BODY,
           "nodes":["Search","Cache"],"edges":[
               {"source":"Search","target":"Cache","label":"may enable","evidence_source":"note","evidence":[one,two]}]}
    assert _candidate_result([fig],md,[]) == ([fig],False)
    wrong = {**fig,"edges":[{**fig["edges"][0],"label":"enable"}]}
    assert _candidate_result([wrong],md,[]) == ([],True)
    class Model:
        settings = SimpleNamespace(llm_input_text_limit=10000)
        def input_characters(self, _, payload): return 100
        async def generate(self, operation, payload, validate):
            edge, = payload["figures"][0]["edges"]
            assert edge["evidence"] == [one,two]
            contexts = [payload["contexts"][key] for key in edge["context_refs"]]
            assert all(any(part in context for context in contexts) for part in (one,two))
            from .visual_review_fakes import observed_review
            return validate(observed_review({"editorial":[{"id":"F1","plain_answer":"Not sufficient.","verdict":"diagram_clearer"}],
                             "reviews":[{"id":"F1E1","supported":False}]}, payload))
    assert asyncio.run(_review_reading_value([fig],VisualJob({"chapter_id":"C"},md,()),Model())) == []


def test_array_feedback_names_missing_excerpt_indexes_without_echoing_contents():
    from app.analysis.visual_pass import _candidate_feedback
    other = "Another sentence found only in material."
    figure = {**COMP, "evidence_source":"note", "evidence":[BODY,other,"not present"]}
    feedback = _candidate_feedback([figure],BODY,[other])
    assert "第2、3段" in feedback and "finished_markdown / note_excerpts" in feedback
    assert other not in feedback and "not present" not in feedback
    edge = {"source":"laptop","target":"phone","label":"relates","evidence_source":"note","evidence":[other,BODY]}
    interpretation = {"kind":"interpretation","question":"Where does the request go?","anchor":BODY,
                      "nodes":["laptop","phone"],"edges":[edge]}
    feedback = _candidate_feedback([interpretation],BODY,[other])
    assert "第1图第1边" in feedback and "第1段" in feedback
    assert other not in feedback
