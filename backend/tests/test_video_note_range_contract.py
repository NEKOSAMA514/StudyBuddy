import pytest
from pydantic import ValidationError

from app.analysis.content_types import CONTENT_TYPES
from app.db import Evidence, Task, Video
from app.errors import AppError
from app.recognition.extraction import extraction_config, extraction_signature
from app.videos.schemas import FORMAT_VERSION, VideoChapterPlan, ground_chapters
from app.videos.segments import SegmentPlan
from app.videos.versions import CONCISE_PROMPT_VERSION, check_generation, generation_identity


def span(start, end):
    return {"start_seconds": start, "end_seconds": end}


def source(identifier, start, end, kind="speech"):
    return {"id": identifier, "kind": kind, **span(start, end), "text": f"原文 {identifier}"}


@pytest.fixture
def interleaved():
    evidence = {item["id"]: item for item in (
        source("s1", 8, 18), source("f1", 20, 20, "frame"), source("s2", 28, 32),
        source("f2", 40, 40, "frame"),
    )}
    chapters = [{"chapter_id": "C1", "title": "同一问题的两处讲解", "markdown": "笔记正文",
                 "evidence_ids": ["s1", "s2", "f2"], "time_ranges": [span(8, 20), span(28, 40)]},
                {"chapter_id": "C2", "title": "中间的话题", "markdown": "另一章正文",
                 "evidence_ids": ["f1"], "time_ranges": [span(20, 28)]}]
    return chapters, evidence


def test_outline_requires_nonempty_anchor_id_list():
    chapter = {"title": "主题", "core_question": "问题", "writing_mode": "知识讲解", "topics": ["细节"]}
    for invalid in ({}, {"start_anchor_id": "S1"}, {"start_anchor_ids": []}, {"start_anchor_ids": [" "]}):
        with pytest.raises(ValidationError):
            VideoChapterPlan.model_validate({**chapter, **invalid})
    parsed = VideoChapterPlan.model_validate({**chapter, "start_anchor_ids": ["S1", "F2"]})
    assert parsed.start_anchor_ids == ["S1", "F2"]


def test_range_format_accepts_interleaving_leading_silence_and_final_frame(interleaved):
    chapters, evidence = interleaved
    result = ground_chapters(chapters, [], evidence, 40, format_version=FORMAT_VERSION, primary_ids=list(evidence))
    assert result == [{**chapters[0], "timestamp_basis": "speech"}, {**chapters[1], "timestamp_basis": "frame"}]


@pytest.mark.parametrize(("defect", "code"), [
    ("duplicate primary", "invalid_evidence"), ("omitted primary", "invalid_evidence"),
    ("fabricated start", "invalid_evidence"), ("empty interval", "invalid_evidence"),
    ("out-of-order intervals", "invalid_evidence"), ("time gap", "invalid_timestamp"),
    ("overlapping chapters", "invalid_timestamp"), ("fabricated aggregate", "invalid_timestamp"),
])
def test_range_format_rejects_invalid_grounding(interleaved, defect, code):
    chapters, evidence = interleaved
    first, second = chapters
    if defect == "duplicate primary":
        second["evidence_ids"].append("s2")
    elif defect == "omitted primary":
        first["evidence_ids"].remove("f2")
    elif defect == "fabricated start":
        first["time_ranges"][0]["start_seconds"] = 7
    elif defect == "empty interval":
        first["time_ranges"].insert(1, span(20, 21))
    elif defect == "out-of-order intervals":
        first["time_ranges"].reverse()
    elif defect == "time gap":
        second["time_ranges"][0]["end_seconds"] = 27
    elif defect == "overlapping chapters":
        second["time_ranges"][0]["end_seconds"] = 29
    elif defect == "fabricated aggregate":
        first.update(span(8, 40))
    with pytest.raises(AppError) as exc:
        ground_chapters(chapters, [], evidence, 40, format_version=FORMAT_VERSION, primary_ids=list(evidence))
    assert exc.value.code == code


def test_duration_frame_stays_with_previous_segment():
    plan = SegmentPlan([source("a", 100, 102), source("b", 1900, 1902), source("f", 2000, 2000, "frame")], 2000)
    assert plan.ranges(0, 3, 3) == (True, [(0, 1900, 0, 1), (1900, 2000, 1, 3)])


def test_saved_ranges_can_have_gaps_between_chapters(interleaved):
    chapters, evidence = interleaved
    chapters[1]["time_ranges"] = [span(20, 24)]
    grounded = ground_chapters(chapters, [], evidence, 40, format_version=FORMAT_VERSION)
    assert grounded[1]["time_ranges"] == [span(20, 24)]


def test_terminal_frame_can_be_the_only_material(tmp_path):
    from app.config import Settings
    from app.videos.detailed import DetailedVideoGeneration
    from .fakes import FakeModel
    import asyncio

    model = FakeModel(Settings())
    flow = DetailedVideoGeneration("terminal", model, model.settings, tmp_path, [source("f", 20, 20, "frame")],
                                   20, asyncio.Event(), lambda: None, lambda _: None, {})
    chapter, = asyncio.run(flow.run())["chapters"]
    assert chapter["evidence_ids"] == ["f"] and chapter["time_ranges"] == [span(20, 20)]


def test_check_generation_keeps_concise_identity_and_rejects_old_detailed_format():
    concise = generation_identity("concise")
    assert concise == {"generation_version": 4, "generation_flow": "video-flow-v20-30-minute-segments",
                       "prompt_version": CONCISE_PROMPT_VERSION}
    check_generation({"note_style": "concise", **concise})
    detailed = generation_identity("detailed")
    assert detailed["generation_version"] == FORMAT_VERSION
    assert detailed["prompt_version"] != concise["prompt_version"]
    check_generation(detailed)
    with pytest.raises(AppError) as exc:
        check_generation({**detailed, "generation_version": 4})
    assert exc.value.code == "generation_changed"


def test_range_api_reads_versioned_chapters_and_raw_issue_evidence(client, app, interleaved):
    chapters, evidence = interleaved
    evidence["raw"] = source("raw", 4, 5, "frame")
    config = extraction_config(app.state.pipeline.get_settings())
    prefix = f"video-{extraction_signature(config)}-"
    for chapter in chapters:
        chapter["evidence_ids"] = [prefix + identifier for identifier in chapter["evidence_ids"]]
    issue = {"chapter_id": "C1", "evidence_ids": [prefix + "raw"], "reason": "术语存疑", "quote": "原文 raw"}
    recap_issue = {"chapter_id": "C1", "evidence_ids": [prefix + "s1", prefix + "s2"], "reason": "两处说明不同"}
    notes = {"format_version": FORMAT_VERSION, "note_style": "detailed", "title": "详尽内容",
             "tags": [], "overview_paragraphs": ["概况"], "chapters": chapters, "source_issues": [issue, recap_issue],
             "evidence_ids": [prefix + i for i in evidence if i != "raw"], "source_ids": [prefix + i for i in evidence],
             "complete": True, "model": "test", "prompt_version": "test", "coverage_note": "", "basis": ["speech", "frame"],
             "content_type": CONTENT_TYPES["课程或教材"]}
    archived = {**notes, "format_version": 5, "range_selection": "chapter", "source_issues": [],
                "chapters": [{**chapters[0], "time_ranges": [{**span(8, 18), "timestamp_basis": "speech"},
                                                            {**span(28, 32), "timestamp_basis": "speech"}],
                              "evidence_ids": [prefix + "s1", prefix + "s2"]}],
                "evidence_ids": [prefix + "s1", prefix + "s2"]}
    with app.state.sessions.begin() as session:
        session.add(Video(id="video", filename="讲解.mp4", fingerprint="range-api", size_bytes=1, duration=40, video_codec="h264"))
        session.flush()
        for identifier, item in evidence.items():
            session.add(Evidence(video_id="video", **{**item, "id": prefix + identifier}))
        session.add(Task(id="range", video_id="video", status="succeeded", result=notes, config=config))
        session.add(Task(id="archived", video_id="video", status="succeeded", result=archived, config=config))

    response = client.get("/api/v1/analyses/range")
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["chapters"][0] == {**chapters[0], "timestamp_basis": "speech"}
    assert value["source_issues"] == [{**issue, **span(4, 5)}, {**recap_issue, "time_ranges": [
        {**span(8, 18), "timestamp_basis": "speech"}, {**span(28, 32), "timestamp_basis": "speech"}]}]
    response = client.get("/api/v1/analyses/archived")
    assert response.status_code == 200, response.text
    assert response.json()["chapters"] == archived["chapters"]
    versions = client.get("/api/v1/videos/video/analyses").json()
    assert {item["id"] for item in versions} == {"range", "archived"}
    raw = client.get("/api/v1/videos/video/evidence?task_id=range").json()
    assert {item["id"] for item in raw} == set(notes["source_ids"])
    for output_format in ("txt", "md"):
        for identifier, ranges, aggregate in (
            ("range", ["00:08–00:20", "00:28–00:40"], "00:08–00:40"),
            ("archived", ["00:08–00:18", "00:28–00:32"], "00:08–00:32"),
        ):
            export = client.get(f"/api/v1/analyses/{identifier}/notes?format={output_format}")
            assert export.status_code == 200, export.text
            assert all(f"[{value}]" in export.text for value in ranges) and f"[{aggregate}]" not in export.text
