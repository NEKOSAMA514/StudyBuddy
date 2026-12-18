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
