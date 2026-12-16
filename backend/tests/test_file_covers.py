import json

import pytest
from fastapi.testclient import TestClient

from app.db import Document, DocumentTask, Task, Video
from app.main import create_app
from .support import completed_download


@pytest.mark.parametrize("kind", ["video", "document"])
def test_cover_title_follows_complete_versions_not_active_task_or_filename(client, app, kind):
    video = kind == "video"
    model, task = (Video, Task) if video else (Document, DocumentTask)
    fields = {"duration": 3, "video_codec": "h264"} if video else {"format": "md", "unit_count": 1, "character_count": 3}
    path = "/api/v1/videos" if video else "/api/v1/documents"
    with app.state.sessions.begin() as session:
        for key in ["one", "two"]:
            session.add(model(id=key, fingerprint=key, filename="同名资料", size_bytes=10, **fields))
        session.flush()
        for key, date, status in [("old", "2026-10-01", "succeeded"), ("new", "2026-10-02", "running")]:
            result = {"format_version": 4 if video else 1, "title": "原笔记 v1.2" if key == "old" else "未完成",
                      "chapters": [{"markdown": "不要传递正文"}]}
            if not video or key == "new":
                result["complete"] = key == "old"
            params = {"video_id": "one"} if video else {"document_id": "one", "completed_at": date}
            session.add(task(id=key, config={}, status=status, result=result, updated_at=date, **params))
    listing = {item["id"]: item for item in client.get(path).json()}
    assert listing["one"]["latest_task"]["id"] == "new"
    assert listing["one"]["note_title"] == "原笔记 v1.2"
    assert not listing["two"].get("note_title")
    assert "不要传递正文" not in str(listing)
    for status, title, expected in [("failed", "失败的标题", "原笔记 v1.2"),
                                     ("succeeded", "  正式版  ", "正式版"), ("succeeded", "   ", None)]:
        with app.state.sessions.begin() as session:
            row = session.get(task, "new")
            row.status = status
            row.result = {**row.result, "title": title, "complete": True}
        item = next(item for item in client.get(path).json() if item["id"] == "one")
        assert item.get("note_title") == expected and item["filename"] == "同名资料"


@pytest.mark.parametrize("platform,thumbnail,expected", [
    ("bilibili", "http://i0.hdslb.com/bfs/archive/abc.jpg?sign=private#private", "https://i0.hdslb.com/bfs/archive/abc.jpg"),
    ("youtube", "https://i.ytimg.com/vi/hh73MR7j_WM/hqdefault.jpg?s=private", "https://i.ytimg.com/vi/hh73MR7j_WM/hqdefault.jpg"),
    ("bilibili", "https://i0.hdslb.com.evil.invalid/bfs/archive/abc.jpg", None),
    ("bilibili", "https://user:private@i0.hdslb.com/bfs/archive/abc.jpg", None),
    ("youtube", "https://i.ytimg.com/vi/zz73MR7j_WM/default.jpg", None),
    ("youtube", "file:///private.jpg", None),
])
def test_import_keeps_only_matching_public_thumbnails(client, app, video_file, platform, thumbnail, expected):
    identifier, source = completed_download(app, video_file)
    path = source.parent / "task.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state.update(url="https://youtu.be/hh73MR7j_WM", metadata={"thumbnail": thumbnail})
    if platform == "bilibili":
        state["metadata"]["source"] = {"platform": "bilibili", "video_id": "BV1UhpK6RErH"}
    path.write_text(json.dumps(state), encoding="utf-8")
    response = client.post(f"/api/v1/video-downloads/{identifier}/import")
    assert response.status_code == 201
    for record in [response.json(), client.get("/api/v1/videos").json()[0]]:
        assert record["media_info"].get("thumbnail") == expected
        assert "private" not in str(record) and "thumbnail" not in record["media_info"]["source"]


@pytest.mark.parametrize("bili", [True, False])
def test_existing_notes_reuse_only_matching_saved_cover_without_writing_back(app, video_file, bili):
    if bili:
        origin = {"platform": "bilibili", "video_id": "BV1UhpK6RErH", "page": 2, "cid": 456,
                  "url": "https://www.bilibili.com/video/BV1UhpK6RErH?p=2"}
        other = {**origin, "cid": 123}
        thumbnail = "https://i0.hdslb.com/bfs/archive/abc.jpg"
    else:
        origin = {"platform": "youtube", "video_id": "hh73MR7j_WM", "url": "https://www.youtube.com/watch?v=hh73MR7j_WM"}
        other = {**origin, "video_id": "zz73MR7j_WM"}
        thumbnail = "https://i.ytimg.com/vi/hh73MR7j_WM/hqdefault.jpg"
    _, source = completed_download(app, video_file)
    path = source.parent / "task.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    metadata = {"thumbnail": thumbnail + "?sign=private"}
    if bili:
        metadata["source"] = origin
    state.update(url=origin["url"] if bili else "https://youtu.be/hh73MR7j_WM", metadata=metadata)
    saved = json.dumps(state).encode()
    path.write_bytes(saved)
    with app.state.sessions.begin() as session:
        for key, media in [("match", {"source": origin}), ("other", {"source": other}), ("local", {})]:
            session.add(Video(id=key, fingerprint=key, filename="同名.mp4", size_bytes=10, duration=3,
                              video_codec="h264", media_info=media))
    with TestClient(create_app(app.state.pipeline.get_settings(), start_worker=False)) as restarted:
        listing = {item["id"]: item["media_info"] for item in restarted.get("/api/v1/videos").json()}
        assert listing["match"] == {"source": origin, "thumbnail": thumbnail}
        assert "thumbnail" not in listing["other"] and "thumbnail" not in listing["local"]
    assert path.read_bytes() == saved
    with app.state.sessions() as session:
        assert session.get(Video, "match").media_info == {"source": origin}
