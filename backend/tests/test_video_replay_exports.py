import pytest
from app.videos.notes import notes_markdown, notes_text


@pytest.mark.parametrize("version", [4, 5, 6])
def test_detailed_export_lists_each_saved_replay_range(version):
    ranges = [{"start_seconds": 5, "end_seconds": 12}, {"start_seconds": 37, "end_seconds": 46}]
    location = ranges[0] if version == 4 else {"time_ranges": ranges}
    if version == 5:
        ranges[0]["timestamp_basis"] = "frame"
        ranges[1]["timestamp_basis"] = "speech"
        progress = {"published_chapters": 1, "completed_chapters": 1, "total_chapters": 2}
        notice = "可读 1/2 章，已完成 1/2 章"
    else:
        location["timestamp_basis"] = "frame"
        progress = {"completed_segments": 1, "total_segments": 2, "covered_until_seconds": 60}
        notice = "已完成 1/2 段，覆盖 00:00–01:00"
    result = {"format_version": version, "complete": False, "title": "视频测试", "tags": [],
              "overview_paragraphs": [], "source_issues": [], **progress,
              "chapters": [{"chapter_id": "C1", "title": "两段材料", "markdown": "正文。", **location}]}
    if version == 5:
        result["source_issues"] = [{"reason": "用词存疑。", "time_ranges": ranges}]
    txt = notes_text("sample.mp4", 120, result)
    md = notes_markdown("sample.mp4", 120, result)
    assert notice in txt and notice in md
    assert "00:05–00:46" not in txt and "00:05–00:46" not in md
    if version == 4:
        assert "[00:05–00:12]\n正文。" in txt
        assert "[00:05–00:12]\n\n正文。" in md
    else:
        assert "[00:05–00:12]\n[00:37–00:46]\n正文。" in txt
        assert "[00:05–00:12]\n\n[00:37–00:46]\n\n正文。" in md
    if version == 5:
        assert "00:05 - 00:12\n00:37 - 00:46" in txt
        assert "00:05 - 00:12\n\n00:37 - 00:46" in md
