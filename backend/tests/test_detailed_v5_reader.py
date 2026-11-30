import pytest

from app.db import Evidence, Task, Video


def time_range(left, right, basis="speech"):
    return {"start_seconds": left, "end_seconds": right, "timestamp_basis": basis}


@pytest.fixture
def saved_result(app):
    result = {
        "format_version": 5, "note_style": "detailed", "complete": True,
        "model": "fake", "prompt_version": "test", "coverage_note": "", "basis": ["speech", "frame"],
        "title": "专题笔记", "tags": [], "overview_paragraphs": [],
        "published_chapters": 2, "completed_chapters": 2, "total_chapters": 2, "notes_revision": 1,
        "chapters": [
            {"chapter_id": "C1", "title": "同一主题", "markdown": "已写正文。", "evidence_ids": ["a", "c"],
             "time_ranges": [time_range(0, 10), time_range(20, 40, "frame")]},
            {"chapter_id": "C2", "title": "中间主题", "markdown": "另一章正文。", "evidence_ids": ["b", "context"],
             "time_ranges": [time_range(10, 20)]},
        ],
        "source_issues": [{"id": "C1-I1", "chapter_id": "C1", "kind": "source_issue",
                           "quote": "引用的上下文", "reason": "回看术语", "evidence_ids": ["a", "context"]}],
        "evidence_ids": ["a", "b", "c", "context"],
        "source_ids": ["a", "b", "c", "context"],
    }

    def save(*, complete=True):
        with app.state.sessions.begin() as session:
            session.add(Video(id="video", fingerprint="fingerprint", filename="讲解.mp4",
                              size_bytes=1, duration=40, video_codec="h264"))
            session.flush()
            for identifier, kind, left, right, text in [
                ("a", "speech", 3, 4, "主要依据"), ("b", "speech", 11, 12, "中间主题"),
                ("c", "frame", 21, 21, "另一处画面"), ("context", "speech", 17, 19, "引用的上下文"),
            ]:
                session.add(Evidence(id=identifier, video_id="video", kind=kind, start_seconds=left,
                                     end_seconds=right, text=text))
            session.add(Task(id="notes", video_id="video", status="succeeded" if complete else "running",
                             stage="completed" if complete else "summarizing", config={}, result=result))

    return result, save


def test_v5_notes_and_exports_keep_disjoint_chapter_and_issue_ranges(client, saved_result):
    result, save = saved_result
    save()
    response = client.get("/api/v1/analyses/notes")
    assert response.status_code == 200, response.text
    notes = response.json()
    assert notes["chapters"] == result["chapters"]
    assert notes["source_ids"] == result["source_ids"]
    issue = notes["source_issues"][0]
    assert issue["quote"] == "引用的上下文"
    assert issue["time_ranges"] == [time_range(3, 4), time_range(17, 19)]
    assert "start_seconds" not in issue and "end_seconds" not in issue
    assert client.get("/api/v1/tasks/notes").json()["notes_state"] == "ready"
    for output in ("txt", "md"):
        exported = client.get(f"/api/v1/analyses/notes/notes?format={output}")
        assert exported.status_code == 200, exported.text
        assert "00:00–00:10、00:20–00:40" in exported.text
        assert "00:03 - 00:04、00:17 - 00:19" in exported.text


def test_v5_partial_notes_allow_unpublished_earlier_and_middle_ranges(client, saved_result):
    result, save = saved_result
    result.update(complete=False, published_chapters=1, evidence_ids=["a", "c"],
                  source_ids=["a", "c", "context"])
    result["chapters"] = result["chapters"][:1]
    result["chapters"][0]["time_ranges"][0]["start_seconds"] = 2
    save(complete=False)
    response = client.get("/api/v1/analyses/notes")
    assert response.status_code == 200, response.text
    assert response.json()["chapters"] == result["chapters"]
    assert "covered_until_seconds" not in response.json()
    assert client.get("/api/v1/tasks/notes").json()["notes_state"] == "partial"
    for output in ("txt", "md"):
        exported = client.get(f"/api/v1/analyses/notes/notes?format={output}")
        assert exported.status_code == 200, exported.text
        assert "可读 1/2 章，已完成 2/2 章" in exported.text
        assert "00:02–00:10、00:20–00:40" in exported.text
        assert "覆盖 00:00" not in exported.text


@pytest.mark.parametrize(("complete", "start"), [(True, 10.5), (False, 9)])
def test_v5_rejects_complete_gaps_and_partial_overlaps(client, saved_result, complete, start):
    result, save = saved_result
    result["complete"] = complete
    result["chapters"][1]["time_ranges"][0]["start_seconds"] = start
    save(complete=complete)
    response = client.get("/api/v1/analyses/notes")
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "invalid_timestamp"


@pytest.mark.parametrize("change", ["wrong_source", "wrong_basis", "wrong_order", "unrelated_quote"])
def test_v5_rejects_misattributed_ranges(client, saved_result, change):
    result, save = saved_result
    first, second = result["chapters"]
    if change == "wrong_source":
        first["evidence_ids"], second["evidence_ids"] = ["a", "b"], ["c"]
    elif change == "wrong_basis":
        first["time_ranges"][1]["timestamp_basis"] = "speech"
    elif change == "unrelated_quote":
        result["source_issues"][0].update(chapter_id="C2", evidence_ids=["c"], quote="另一处画面")
    else:
        result["chapters"].reverse()
    save()
    response = client.get("/api/v1/analyses/notes")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_evidence"


@pytest.mark.parametrize(("begin", "end", "status"), [(3, 4, 200), (1, 4, 400), (3, 10, 400)])
def test_selected_ranges_use_actual_source_times_and_can_share_a_passage(client, saved_result, begin, end, status):
    result, save = saved_result
    result.update(range_selection="chapter", evidence_ids=["a"], source_ids=["a", "context"])
    for chapter in result["chapters"]:
        chapter.update(time_ranges=[time_range(begin, end)], evidence_ids=["a"])
    save()
    response = client.get("/api/v1/analyses/notes")
    assert response.status_code == status, response.text
    if status == 200:
        assert all(c["time_ranges"] == [time_range(3, 4)] for c in response.json()["chapters"])
        assert response.json()["source_issues"][0]["time_ranges"] == [time_range(3, 4), time_range(17, 19)]


def test_v5_merges_only_touching_ranges(client, saved_result):
    result, save = saved_result
    first, middle = result["chapters"]
    first["evidence_ids"].extend(middle["evidence_ids"])
    first["time_ranges"].insert(1, middle["time_ranges"][0])
    result.update(chapters=[first], total_chapters=1, completed_chapters=1, published_chapters=1)
    save()
    notes = client.get("/api/v1/analyses/notes").json()
    assert notes["chapters"][0]["time_ranges"] == [time_range(0, 40)]
    for output in ("md", "txt"):
        assert "00:00–00:40" in client.get(f"/api/v1/analyses/notes/notes?format={output}").text


def test_recent_versions_can_read_and_export_both_formats(client, app, saved_result):
    result, save = saved_result
    save()
    with app.state.sessions.begin() as session:
        session.add(Task(id="previous", video_id="video", status="succeeded", stage="completed",
                         config={}, updated_at="2020-01-01T00:00:00Z",
                         result={**result, "format_version": 4, "source_issues": [],
                                 "chapters": [{"chapter_id": "C1", "title": "旧版章节", "markdown": "旧版正文",
                                               "evidence_ids": ["a"], "start_seconds": 0, "end_seconds": 40}]}))
    versions = client.get("/api/v1/videos/video/analyses").json()
    assert [v["id"] for v in versions] == ["notes", "previous"]
    for version, fmt, expected in [("notes", 5, "同一主题"), ("previous", 4, "旧版正文")]:
        assert client.get(f"/api/v1/analyses/{version}").json()["format_version"] == fmt
        for output in ("txt", "md"):
            assert expected in client.get(f"/api/v1/analyses/{version}/notes?format={output}").text
