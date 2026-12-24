from copy import deepcopy
import json

from app.analysis.inline_visuals import checked_visuals, note_evidence_passages
from app.analysis.visual_material import visual_jobs


ANCHOR = "A separate paragraph explains the process."
QUOTE = "Collect -> Review -> Publish."
FIGURE = {"kind": "flow", "question": "What order does the process follow?",
          "anchor": ANCHOR, "stages": ["Collect", "Review", "Publish"],
          "evidence": QUOTE, "evidence_source": "note"}


def test_note_evidence_is_exact_and_material_default_stays_compatible():
    body = f"{ANCHOR}\n\n{QUOTE}"
    assert checked_visuals([FIGURE], body, []) == [FIGURE]
    old = {k: v for k, v in FIGURE.items() if k != "evidence_source"}
    assert checked_visuals([old], body, [QUOTE]) == [old]
    assert checked_visuals([{**old, "evidence_source": "material"}], body, [QUOTE]) == [old]
    assert not checked_visuals([old], body, [])
    assert not checked_visuals([{**FIGURE, "evidence_source": "unknown"}], body, [QUOTE])
    assert not checked_visuals([{**FIGURE, "evidence": QUOTE.replace(" -> ", "->")}], body, [])
    assert not checked_visuals([{**FIGURE, "stages": ["Publish", "Review", "Collect"]}], body, [])


def test_visible_passages_hide_metadata_and_keep_blocks_independent():
    body = (f"{ANCHOR}\n\n## Visible heading only\n\nVisible **bold text** and [link label](https://secret.example) "
            "<!-- hidden comment --> after comment.\n\n![hidden image label](s.png)\n\n"
            "<!-- visuals: Hidden serialized evidence -->\n\nCollect -> Review\n\n-> Publish.\n\n"
            "1. Collect\n2. Review\n3. Publish")
    passages = note_evidence_passages(body)
    assert "Visible bold text and link label" in passages
    assert "Visible heading only" in passages
    assert "1. Collect\n2. Review\n3. Publish" in passages
    assert all(term not in p for p in passages for term in ("secret.example", "hidden comment",
        "hidden image", "Hidden serialized"))
    assert not checked_visuals([FIGURE], body, [])


def test_note_bars_retain_explicit_numeric_table_but_not_hidden_columns():
    table = "| label | time (s) |\n| --- | --- |\n| Alpha | 12 |\n| Beta | 8 |"
    bars = {"kind": "bars", "question": "Which takes more time?", "anchor": ANCHOR,
            "evidence_source": "note", "evidence": table, "unit": "s",
            "series": [{"label": "Alpha", "value": 12}, {"label": "Beta", "value": 8}]}
    assert checked_visuals([bars], f"{ANCHOR}\n\n{table}", []) == [bars]
    modified = deepcopy(bars)
    modified["series"][0]["value"] = 8
    assert not checked_visuals([modified], f"{ANCHOR}\n\n{table}", [])
    hidden = table.replace("| Alpha | 12 |", "| Alpha | 12 | hidden unused cell |")
    assert not any("hidden unused cell" in p for p in note_evidence_passages(hidden))


def test_interpretation_edge_has_independent_note_or_material_source():
    one, two = "Collect enables review.", "Review enables publication."
    figure = {"kind": "interpretation", "question": "How are the steps related?", "anchor": ANCHOR,
              "nodes": ["Collect", "Review", "Publication"], "edges": [
                  {"source": "Collect", "target": "Review", "label": "enables", "evidence": one,
                   "evidence_source": "note"},
                  {"source": "Review", "target": "Publication", "label": "enables", "evidence": two}]}
    assert checked_visuals([figure], f"{ANCHOR}\n\n{one}", [two]) == [figure]
    other = deepcopy(figure)
    other["edges"][1]["evidence_source"] = "note"
    assert not checked_visuals([other], f"{ANCHOR}\n\n{one}", [two])


def test_graph_and_scene_inherit_note_source_and_keep_their_checks():
    text = "Collect enables Review. Review enables Publication."
    graph = {"kind": "graph", "question": "How are the steps related?", "anchor": ANCHOR,
             "evidence": text, "evidence_source": "note", "nodes": ["Collect", "Review", "Publication"],
             "edges": [{"source": "Collect", "target": "Review", "label": "enables", "evidence": "Collect enables Review"},
                       {"source": "Review", "target": "Publication", "label": "enables", "evidence": "Review enables Publication"}]}
    assert checked_visuals([graph], f"{ANCHOR}\n\n{text}", []) == [graph]
    wrong = deepcopy(graph)
    wrong["edges"][0]["evidence_source"] = "material"
    assert not checked_visuals([wrong], f"{ANCHOR}\n\n{text}", [text])
    wrong = deepcopy(graph)
    wrong["edges"][0]["target"] = "Publication"
    assert not checked_visuals([wrong], f"{ANCHOR}\n\n{text}", [])
    first, second = "first: Search is pending", "then: Search is complete, Cache is populated"
    text = first + "\n" + second
    scene = {"kind": "scene", "question": "How do states change?", "anchor": ANCHOR,
             "evidence": text, "evidence_source": "note", "entities": ["Search", "Cache"], "frames": [
                 {"label": "first", "evidence": first, "states": ["pending", None]},
                 {"label": "then", "evidence": second, "states": ["complete", "populated"]}]}
    assert checked_visuals([scene], f"{ANCHOR}\n\n{text}", []) == [scene]
    wrong = deepcopy(scene)
    wrong["frames"][1]["evidence"] = second.replace(",", "，")
    assert not checked_visuals([wrong], f"{ANCHOR}\n\n{text}", [])


def test_cross_chapter_exact_citation_stays_with_current_anchor_after_serialization():
    note = {"note_style": "detailed", "chapters": [
        {"chapter_id": "C1", "markdown": ANCHOR, "source_ids": []},
        {"chapter_id": "C2", "markdown": QUOTE, "source_ids": []}]}
    batch = visual_jobs(note, [], "document")
    first, second = batch.jobs
    batch.apply(first, [FIGURE])
    batch.apply(second, [FIGURE])
    saved = json.loads(json.dumps(batch.finish()))
    assert saved["chapters"][0]["visuals"] == [FIGURE]
    assert "visuals" not in saved["chapters"][1]
    reloaded = visual_jobs(saved, [], "document")
    reloaded.apply(reloaded.jobs[0], saved["chapters"][0]["visuals"])
    assert reloaded.finish() == saved


def test_actual_linked_list_quote_spans_adjacent_safe_blocks_without_fabrication():
    quote = ("插入新结点 s 到 p 后面只改两根指针：\n"
             "1. `s->next = p->next;` 让 s 接上 p 原来的后继；\n"
             "2. `p->next = s;` 再让 p 指向 s。\n\n"
             "两步不能颠倒。若先执行 `p->next = s;`，p 原来的后继就找不到了，链表从该处断开，后面整段丢失。")
    markdown = "## 在 p 后插入：先连后断[00:16](#video-time-16.69)\n" + quote
    candidate = {"kind": "steps", "question": "为什么必须先连后断？", "section": "在 p 后插入：先连后断",
                 "evidence_source": "note", "evidence": quote, "nodes": ["p", "s", "p 原来的后继"],
                 "initial": ["p 原来的后继", None, None], "tracks": [
                     {"label": "正确顺序", "operations": [{"source": "s", "ref": "p", "mode": "copy", "label": "先连"},
                      {"source": "p", "ref": "s", "mode": "point", "label": "后断"}]},
                     {"label": "颠倒顺序", "operations": [{"source": "p", "ref": "s", "mode": "point", "label": "先断"},
                      {"source": "s", "ref": "p", "mode": "copy", "label": "后连"}]}]}
    assert checked_visuals([candidate], markdown, [])
    assert not checked_visuals([candidate], markdown.replace("\n\n两步", "\n\n<!-- hidden -->\n\n两步"), [])
    assert not checked_visuals([candidate], markdown.replace("\n\n两步", "\n\n另一段可见内容。\n\n两步"), [])
    assert not any("hidden.example" in p for p in note_evidence_passages(
        "1. visible text\n\n   [hidden]: https://hidden.example\n\n2. other text"))
    assert not any("#video-time" in p for p in note_evidence_passages(markdown))


def test_reader_titles_and_final_detailed_overview_are_citable_not_concise_preview():
    base = {"note_style": "detailed", "title": "Title about process", "overview_paragraphs": [QUOTE],
            "chapters": [{"chapter_id": "C1", "title": "Chapter title", "markdown": ANCHOR, "source_ids": []}]}
    batch = visual_jobs(base, [], "document")
    job, = batch.jobs
    assert QUOTE in job.note_passages and "Chapter title" in job.note_passages and "Title about process" in job.note_passages
    batch.apply(job, [FIGURE])
    assert batch.finish()["chapters"][0]["visuals"] == [FIGURE]
    concise = visual_jobs({**base, "note_style": "concise"}, [], "document")
    assert QUOTE not in concise.jobs[0].note_passages
    concise.apply(concise.jobs[0], [FIGURE])
    assert "visuals" not in concise.finish()["chapters"][0]


def test_arranged_video_uses_all_retained_sections_never_omitted_content():
    from app.videos.concise_arrangement import assemble, section_catalog
    evidence = {"e": {"id": "e", "kind": "speech", "start_seconds": 0, "end_seconds": 8, "text": "Other material"}}
    original = {"chapter_id": "S1", "title": "Process", "evidence_ids": ["e"],
                "time_anchor_ids": ["e", "e", "e"], "evidence_spans": [
                    {"evidence_id": "e", "start_offset": 0, "end_offset": 14}],
                "markdown": f"## Introduction [00:00](#video-time-0)\n\n{ANCHOR}\n\n"
                            f"## Actual process [00:00](#video-time-0)\n\n{QUOTE}\n\n"
                            "## Omitted [00:00](#video-time-0)\n\nPrepare -> Review -> Release."}
    plan = {"title": "Process", "groups": [{"title": "Intro", "sections": ["S1.1"]},
        {"title": "Process", "sections": ["S1.2"]}], "omitted": ["S1.3"]}
    _, display = assemble(plan, section_catalog([original], evidence))
    note = {"note_style": "concise", "chapters": display, "source_chapters": [original],
            "arrangement": plan, "arrangement_version": 2}
    batch = visual_jobs(note, evidence, "video")
    job, = batch.jobs
    omitted = {**FIGURE, "evidence": "Prepare -> Review -> Release.", "stages": ["Prepare", "Review", "Release"]}
    batch.apply(job, [omitted])
    assert "visuals" not in batch.finish()["chapters"][0]
    batch.apply(job, [FIGURE])
    saved = json.loads(json.dumps(batch.finish()))
    assert saved["chapters"][0]["visuals"] == [FIGURE]
    catalog = section_catalog(saved["source_chapters"], evidence, arrangement=plan)
    assert assemble(plan, catalog)[1] == saved["chapters"]


def test_disjoint_note_quotes_roundtrip_and_reject_fabrication_or_wrong_origin():
    parts = ["Collect -> Review", "Review -> Publish"]
    figure = {**FIGURE, "evidence": parts}
    note = {"note_style": "detailed", "chapters": [
        {"chapter_id":"C1", "markdown":ANCHOR, "source_ids":[]},
        {"chapter_id":"C2", "markdown":parts[0] + "\n\nUnrelated discussion.", "source_ids":[]},
        {"chapter_id":"C3", "markdown":parts[1], "source_ids":[]}]}
    batch = visual_jobs(note, [], "document")
    batch.apply(batch.jobs[0], [figure])
    saved = json.loads(json.dumps(batch.finish()))
    assert saved["chapters"][0]["visuals"] == [figure]
    check = visual_jobs(saved, [], "document")
    check.apply(check.jobs[0], saved["chapters"][0]["visuals"])
    assert check.finish() == saved
    body = ANCHOR + "\n\n" + "\n\nOther words.\n\n".join(parts)
    for evidence in (["Collect -> Review", "Review -> Invented"], ["Collect -> Review", "Review -> PublisH"], ["Collect -> Review", "Collect -> Review"], "Collect -> Review -> Publish", ["Collect", "Review", "Publish"]):
        assert not checked_visuals([{**figure, "evidence":evidence}], body, [])
    assert not checked_visuals([{**figure,"evidence_source":"material"}], body, parts)
    hidden = body + "\n\n<!-- A hidden claim. -->"
    assert not checked_visuals([{**figure, "evidence":[parts[0], "A hidden claim."]}], hidden, [])


def test_disjoint_graph_and_bars_check_each_relation_and_value_independently():
    one, two = "Collect enables Review.", "Review enables Publication."
    body = ANCHOR + "\n\n" + one + "\n\nOther topic.\n\n" + two
    graph = {"kind":"graph", "question":"How do stages relate?", "anchor":ANCHOR,
             "nodes":["Collect","Review","Publication"], "evidence_source":"note", "evidence":[one,two],
             "edges":[{"source":"Collect","target":"Review","label":"enables","evidence":one},
                      {"source":"Review","target":"Publication","label":"enables","evidence":two}]}
    assert checked_visuals([graph],body,[]) == [graph]
    wrong = deepcopy(graph)
    wrong["edges"][0]["evidence"] = one + two
    assert not checked_visuals([wrong],body,[])
    wrong = deepcopy(graph)
    wrong["edges"][1]["label"] = "does not enable"
    assert not checked_visuals([wrong],body,[])
    bars = {"kind":"bars","question":"Which takes longer?","anchor":ANCHOR,"unit":"s",
            "evidence_source":"note","evidence":["Alpha: 12 s","Beta: 8 s"],
            "series":[{"label":"Alpha","value":12},{"label":"Beta","value":8}]}
    body = ANCHOR + "\n\nAlpha: 12 s\n\nOther content.\n\nBeta: 8 s."
    assert checked_visuals([bars],body,[]) == [bars]
    for invalid in (["Alpha: 12", "Beta: 8 s"],["Alpha: 12 s","Beta: 8 ms"],["Alpha: 12 s","Beta: 8 s","Beta: 9 s"]):
        assert not checked_visuals([{**bars,"evidence":invalid}],body+"\n\nBeta: 8 ms.\n\nBeta: 9 s.",[])


def test_disjoint_scene_keeps_frame_binding_and_interpretation_allows_short_exact_excerpts():
    first, second = "first: Search is pending", "then: Search is complete, Cache is populated"
    body = ANCHOR + "\n\n" + first + "\n\nSeparate discussion.\n\n" + second
    scene = {"kind":"scene","question":"How do states change?","anchor":ANCHOR,"evidence":[first,second],
             "evidence_source":"note","entities":["Search","Cache"],"frames":[
                 {"label":"first","evidence":first,"states":["pending",None]},
                 {"label":"then","evidence":second,"states":["complete","populated"]}]}
    assert checked_visuals([scene],body,[]) == [scene]
    wrong = deepcopy(scene)
    wrong["evidence"].reverse()
    assert not checked_visuals([wrong],body,[])
    edge = {"source":"Search","target":"Cache","label":"enables","evidence_source":"note","evidence":["Search","Cache"]}
    fig = {"kind":"interpretation","question":"How are they related?","anchor":ANCHOR,
           "nodes":["Search","Cache"],"edges":[edge]}
    assert checked_visuals([fig],body,[]) == [fig]  # structural proof only; semantic review required
    wrong = deepcopy(fig)
    wrong["edges"][0]["evidence"]=["Search","missing"]
    assert not checked_visuals([wrong],body,[])


def test_disjoint_numbered_flow_matches_real_transition_ordinals():
    one, two = "1. Collect\n2. Review", "2. Review\n3. Publish"
    body = ANCHOR + "\n\n" + one + "\n\nAdditional explanation.\n\n" + two
    assert checked_visuals([{**FIGURE,"evidence":[one,two]}],body,[])
    wrong = two.replace("3. Publish", "2. Publish")
    assert not checked_visuals([{**FIGURE,"evidence":[one,wrong]}],body+"\n\n"+wrong,[])
