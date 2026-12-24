from copy import deepcopy

import pytest

from app.analysis.visual_material import visual_jobs


ANCHOR = "The two clients send messages differently."
SOURCE = "Client A sends to server. Client B sends to peer."
FIGURE = {"kind": "compare", "question": "Where does the message go?", "anchor": ANCHOR,
          "evidence": SOURCE, "cases": [
              {"label": "A", "subject": "Client A", "target": "Server", "relation": "sends"},
              {"label": "B", "subject": "Client B", "target": "Peer", "relation": "sends"}]}


def test_document_uses_only_chapter_slices_and_preserves_note():
    whole = "unrelated prefix " + SOURCE + " unrelated suffix"
    records = [{"id": "u", "text": whole}, {"id": "other", "text": "another chapter"}]
    start = whole.index(SOURCE)
    note = {"note_style": "detailed", "chapters": [
        {"chapter_id": "C1", "markdown": ANCHOR, "source_ids": ["u"],
         "source_spans": [{"unit_id": "u", "start_offset": start, "end_offset": start + len(SOURCE)}]},
        {"chapter_id": "C2", "markdown": "Other chapter text", "source_ids": ["other"]}]}
    original = deepcopy(note)
    batch = visual_jobs(note, records, "document")
    first, second = batch.jobs
    assert first.sources == (SOURCE,)
    assert second.sources == ("another chapter",)
    batch.apply(first, [{**FIGURE, "evidence": "unrelated prefix"}])
    assert "visuals" not in batch.finish()["chapters"][0]
    batch.apply(first, [FIGURE])
    assert batch.finish()["chapters"][0]["visuals"] == [FIGURE]
    assert note == original


def record(identifier, start, end, text, kind="speech"):
    return {"id": identifier, "start_seconds": start, "end_seconds": end, "text": text, "kind": kind}


@pytest.mark.parametrize("kind,gap,joined", [("speech", .1, True), ("frame", .1, False),
                                              ("speech", 10, False)])
@pytest.mark.parametrize("style", ["detailed", "concise"])
def test_video_joins_only_adjacent_speech(kind, gap, joined, style):
    first, second = SOURCE.split(". ", 1)
    evidence = [record("a", 0, 2, first + "."), record("b", 2 + gap, 4 + gap, second, kind)]
    note = {"note_style": style, "chapters": [{"chapter_id": "C1", "markdown": ANCHOR,
        "evidence_ids": ["a", "b"], "time_ranges": [{"start_seconds": 0, "end_seconds": 18}]}]}
    if style == "concise":
        note["chapters"][0]["evidence_spans"] = [
            {"evidence_id": item["id"], "start_offset": 0, "end_offset": len(item["text"])} for item in evidence]
    batch = visual_jobs(note, evidence, "video")
    job, = batch.jobs
    assert evidence[0]["text"] in job.sources and second in job.sources
    batch.apply(job, [FIGURE])
    chapter, = batch.finish()["chapters"]
    if joined:
        assert chapter["visuals"] == [{**FIGURE, "evidence": first + ".\n" + second}]
    else:
        assert "visuals" not in chapter


def test_non_owned_intervening_speech_is_not_bridged():
    evidence = [record("a", 0, 1, "Client A sends."), record("b", 1, 1.1, "Another cue."),
                record("c", 1.1, 2, "Client B sends.")]
    note = {"note_style": "detailed", "chapters": [{"chapter_id": "C1", "markdown": ANCHOR,
        "evidence_ids": ["a", "c"], "time_ranges": [{"start_seconds": 0, "end_seconds": 2}]}]}
    job, = visual_jobs(note, evidence, "video").jobs
    assert job.sources == ("Client A sends.", "Client B sends.")


@pytest.mark.parametrize("owned_middle", [False, True])
def test_concise_video_cannot_join_across_unowned_or_truncated_cue(owned_middle):
    evidence = [record("a", 0, 1, "Client A sends."), record("b", 1, 1.1, "Another cue."),
                record("c", 1.1, 2, "Client B sends.")]
    spans = [{"evidence_id": "a", "start_offset": 0, "end_offset": len(evidence[0]["text"])},
             {"evidence_id": "c", "start_offset": 0, "end_offset": len(evidence[2]["text"])}]
    if owned_middle:
        spans.insert(1, {"evidence_id": "b", "start_offset": 0, "end_offset": 7})
    note = {"note_style": "concise", "chapters": [{"chapter_id": "S1", "markdown": ANCHOR,
            "evidence_ids": [span["evidence_id"] for span in spans], "evidence_spans": spans}]}
    job, = visual_jobs(note, evidence, "video").jobs
    expected = ("Client A sends.", "Another", "Client B sends.") if owned_middle else ("Client A sends.", "Client B sends.")
    assert job.sources == expected


def test_concise_arrangement_retains_figures_only_in_kept_body_and_preserves_contract():
    from app.videos.concise import source_signature, validate_result
    from app.videos.concise_arrangement import assemble, section_catalog

    first, second = SOURCE.split(". ", 1)
    evidence = {"raw": record("raw", 0, 2, first + "."), "next": record("next", 2.1, 5, second)}
    original = {"chapter_id": "S1", "title": "Clients", "evidence_ids": ["raw", "next"],
                "time_anchor_ids": ["raw", "raw"], "evidence_spans": [
                    {"evidence_id": identifier, "start_offset": 0, "end_offset": len(item["text"])}
                    for identifier, item in evidence.items()],
                "start_seconds": 0, "end_seconds": 5, "timestamp_basis": "speech",
                "markdown": f"## Retained [00:00](#video-time-0)\n\n{ANCHOR}\n\n"
                            "## Removed [00:00](#video-time-0)\n\nThis paragraph is omitted."}
    plan = {"title": "Clients", "groups": [{"title": "Retained", "sections": ["S1.1"]}],
            "omitted": ["S1.2"]}
    _, display = assemble(plan, section_catalog([original], evidence))
    note = {"note_style": "concise", "title": plan["title"], "chapters": display,
            "source_chapters": [original], "arrangement": plan, "arrangement_version": 2,
            "source_anchor_version": 1, "source_digest": source_signature(list(evidence.values())),
            "complete": True, "completed_segments": 1, "total_segments": 1,
            "covered_until_seconds": 5, "source_cursor": {"evidence_id": "next", "offset": len(second)}}
    assert validate_result(note, evidence, 5) == display
    before = deepcopy(note)
    batch = visual_jobs(note, evidence, "video")
    job, = batch.jobs
    assert "This paragraph is omitted." not in job.markdown
    batch.apply(job, [{**FIGURE, "anchor": "This paragraph is omitted."}])
    assert "visuals" not in batch.finish()["chapters"][0]
    batch.apply(job, [FIGURE])
    result = batch.finish()
    expected = {**FIGURE, "evidence": first + ".\n" + second}
    assert result["source_chapters"][0]["visuals"] == [expected]
    assert result["chapters"][0]["visuals"] == [expected]
    assert validate_result(result, evidence, 5) == result["chapters"]
    assert note == before
