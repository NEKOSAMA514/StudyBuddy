import asyncio
from copy import deepcopy

import pytest

from app.errors import AppError, TaskPaused
from app.videos.concise import ConciseVideoGeneration, validate_result
from app.videos.model import ModelClient
from .test_note_styles import concise_calls, settings


@pytest.mark.parametrize("case", ["success", "timeout", "budget", "missing", "duplicate", "invented",
                                  "body_failure", "bad_source", "stop"])
def test_multi_segment_delivery_and_recovery(tmp_path, concise_calls, case):
    async def run():
        source = [{"id": f"raw-{i}", "kind": "speech", "text": str(i) * 2200,
                   "start_seconds": 200 * i, "end_seconds": 200 * i + 20} for i in range(4)]
        stop, drafts, events = asyncio.Event(), [], []
        def respond(payload, value):
            if "sections" in payload:
                if case == "timeout":
                    raise TimeoutError()
                ids = value["groups"][0]["sections"]
                if case == "missing":
                    ids.pop()
                elif case == "duplicate":
                    ids.append(ids[0])
                elif case == "invented":
                    ids[0] = "S99.99"
                elif case == "stop":
                    stop.set()
            elif case == "budget":
                value["markdown"] = (value["markdown"] + "\n\n") * 100
            elif case == "body_failure" and drafts:
                value["markdown"] = "## 无正文"
            return value
        concise_calls.hook = respond
        if case == "bad_source":
            source[-1]["end_seconds"] = 900
        async with ModelClient(settings(llm_input_text_limit=5500)) as model:
            model.activity = lambda state, **detail: events.append(detail)
            gen = ConciseVideoGeneration("case", model, model.settings, tmp_path, source, 800, stop,
                lambda: None, lambda _: None, lambda r: drafts.append(deepcopy(r)), "源视频")
            if case in {"body_failure", "bad_source", "stop"}:
                with pytest.raises(TaskPaused if case == "stop" else AppError):
                    await gen.run()
                assert all(not r["complete"] for r in drafts)
                if case != "stop":
                    assert not any("sections" in p for _, p in concise_calls)
                    return
                stop.clear()
                concise_calls.hook = None
                before = len(concise_calls)
                assert (await gen.run())["complete"]
                assert ["sections" in p for _, p in concise_calls[before:]] == [True]
                return
            r = await gen.run()
            assert r["complete"] and r["total_segments"] > 1 and drafts[-1]["complete"] is False
            validate_result(r, {e["id"]: e for e in source}, 800)
            if case == "success":
                assert r["source_chapters"] == drafts[-1]["chapters"] and r["title"] == "全片精读"
                groups = r["arrangement"]["groups"]
                assert groups[0]["sections"][0].startswith(f"S{r['total_segments']}.")
                assert len(concise_calls) == r["total_segments"] + 1
                assert await gen.run() == r and len(concise_calls) == r["total_segments"] + 1
            else:
                assert r["chapters"] == drafts[-1]["chapters"] and "arrangement" not in r
                assert any(e.get("message") == "笔记已生成，全局整理未完成，已按视频顺序保留各段内容。" for e in events)
                if case == "budget":
                    assert len(concise_calls) == r["total_segments"]
    asyncio.run(run())


def test_old_body_and_manifest_cache_not_reused(tmp_path, concise_calls, monkeypatch):
    from app.videos import concise
    async def run():
        source = [{"id": "one", "text": "原文", "kind": "speech", "start_seconds": 0, "end_seconds": 1}]
        async with ModelClient(settings()) as model:
            def make():
                return ConciseVideoGeneration("same", model, model.settings, tmp_path, source, 1,
                    asyncio.Event(), lambda: None, lambda _: None, lambda _: None, "测试")
            with monkeypatch.context() as old:
                old.setattr(concise, "CONCISE_PROMPT_VERSION", "video-notes-v14-styles-characters-6f5c0442aa55")
                previous = await make().run()
            fresh = await make().run()
            assert fresh["generation_key"] != previous["generation_key"]
            assert len(concise_calls) == 2 and len(list(tmp_path.glob("*concise-body*.json"))) == 2
    asyncio.run(run())


def test_arranged_reader_export_marks_and_search(app, client, video_file, concise_calls):
    from app.db import Task
    from app.videos.pipeline import Pipeline
    from .conftest import upload
    from .fakes import FakeRecognizer

    class Recognizer(FakeRecognizer):
        def ocr_video(self, samples, on_sample, **kwargs):
            return [{"text": ch * 2300, "confidence": 99, "start_seconds": t, "end_seconds": t}
                    for ch, t in zip("甲乙丙丁", [0.1, 0.4, 0.9, 1.6])]
    seen = []
    def response(payload, value):
        if "sections" in payload:
            assert len(seen) > 1
            groups = [{"title": "归并主题", "sections": [s["id"] for s in reversed(payload["sections"])]}]
            return {"title": "归并主题", "groups": groups}
        k = len(seen) + 1
        seen.append(k)
        return {**value, "markdown": f"## 小节{k} [回看](#source-E1)\n\n特定要点{k}：条件与公式 " + r"\(v=d/t\)"}
    concise_calls.hook = response
    assert client.put("/api/v1/settings/note-style", json={"summary_prompt": "", "input_text_limit": 5000}).is_success
    assert client.put("/api/v1/settings/model", json={"token": "mock", "stream": False}).is_success
    v = upload(client, video_file)
    tid = client.post(f"/api/v1/videos/{v['id']}/analyses", json={"note_style": "concise"}).json()["task_id"]
    Pipeline(app.state.pipeline.get_settings, app.state.sessions, app.state.diagnostics, Recognizer, ModelClient).run(tid)
    status = client.get(f"/api/v1/tasks/{tid}").json()
    assert status["status"] == "succeeded", status
    base = f"/api/v1/analyses/{tid}"
    result = client.get(base).json()
    chapter, = result["chapters"]
    target = chapter["chapter_id"]
    assert result["model_requests"] == len(seen) + 1
    assert len(chapter["time_ranges"]) > 1
    md = client.get(base + "/notes?format=md").text
    assert md.count("归并主题") == 1 and "#source-" not in md and "#video-time-" not in md
    assert md.count("$v=d/t$") == chapter["markdown"].count("$v=d/t$") == len(seen)
    assert [md.index(f"## 小节{k} ") for k in reversed(seen)] == sorted(md.index(f"## 小节{k} ") for k in seen)
    r = client.put(f"/api/v1/note-marks/video/{tid}", json={"chapter_id": target, "heading_index": 1, "marked": True})
    assert r.is_success
    mark, = client.get("/api/v1/note-marks").json()["items"]
    assert mark["chapter_id"] == target and mark["title"].startswith(f"小节{seen[-1]} ")
    hit, = client.get("/api/v1/notes/search", params={"q": f"特定要点{seen[-1]}"}).json()["items"]
    assert hit["chapter_id"] == target
    # 保留未变的原始记录，把保存的回看秒数伪造后，读取和下载必须拒绝。
    with app.state.sessions.begin() as session:
        task = session.get(Task, tid)
        damaged = deepcopy(task.result)
        original = damaged["source_chapters"][0]
        original["markdown"] = original["markdown"].replace("#video-time-", "#video-time-9", 1)
        task.result = damaged
    assert client.get(base).json()["error"]["code"] == "invalid_timestamp"
    assert client.get(base + "/notes?format=md").json()["error"]["code"] == "invalid_timestamp"
