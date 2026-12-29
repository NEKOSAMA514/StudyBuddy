from .fakes import model_validator
from app.analysis.budgets import message_characters
from .fakes import outline_payload, outline_result, WRITING_STRATEGY
from .fakes import no_delay
from .fakes import run_model
from .fakes import model_content
import asyncio
import json
import os
import subprocess
import sys
import httpx
import pytest
from app.config import Settings
from app.errors import AppError
from app.videos.model import ModelClient
from app.videos.model_input import clean_detailed_evidence
from app.analysis.budgets import OUTPUT_TOKENS
from app.videos.detailed import DetailedVideoGeneration
from pathlib import Path


def configured():
    return ModelClient(Settings(llm_key="test-key-not-real", free_tier_confirmed=True, llm_stream=False))


def test_model_disabled_without_key():
    with pytest.raises(AppError, match="模型设置"):
        run_model(ModelClient(Settings(llm_key="")), "request", [], max_tokens=1024)


@pytest.mark.parametrize("confirmed", [False, True])
def test_model_request_ignores_legacy_confirmation(monkeypatch, confirmed):
    calls = []
    async def post(self, url, **kwargs):
        calls.append(kwargs["headers"]["Authorization"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    model = ModelClient(Settings(llm_key="fake-test", llm_stream=False, free_tier_confirmed=confirmed))
    assert run_model(model, "request", [], max_tokens=32) == "OK"
    assert calls == ["Bearer fake-test"]


def test_empty_usage_is_unknown_rather_than_reported_zero():
    model = configured()
    async def scenario():
        model.record_usage({})
        model.record_usage(None)
        for bad in (True, -1, 1.2, "1.5", {}, [], "bad"):
            model.record_usage({"prompt_tokens": bad})
        assert model.usage_reports == 0
        model.record_usage({"prompt_tokens": 0, "completion_tokens": 0})
        assert model.usage_reports == 1 and model.usage == {"prompt_tokens": 0, "completion_tokens": 0}
    asyncio.run(scenario())


def generation(model):
    evidence = [{"id": f"real-{i}", "kind": "speech", "start_seconds": i, "end_seconds": i + 1,
                 "text": "原始知识"} for i in range(6)]
    return DetailedVideoGeneration("test", model, model.settings, Path("."), evidence, 10, asyncio.Event(), lambda: None, lambda stage: None, {})


def outline():
    return {"content_type": "课程或教材", "writing_strategy": WRITING_STRATEGY, "chapters": [{"title": "主题", "core_question": "问题", "topics": ["知识"], "writing_mode": "知识讲解", "start_anchor_ids": ["E1"]}],
            "video_summary": "视频讨论知识。"}


def chapter():
    return {'chapter_id': 'C1', 'summary': '章节摘要', "markdown": '知识点', "issues": []}


@pytest.mark.parametrize('operation', ['outline', 'chapters'])
@pytest.mark.parametrize('broken', ['```', '``````', '```json```', '```json\n{}', '```\n'])
@pytest.mark.parametrize('recover', [True, False])
def test_malformed_fence_enters_existing_single_repair(monkeypatch, operation, broken, recover):
    model = configured()
    valid = json.dumps(outline()) if operation == 'outline' else model_content({'chapters': [chapter()]})
    outputs = iter([broken, valid if recover else broken])
    requests = []
    async def request(messages, **kwargs):
        requests.append(json.loads(json.dumps(messages)))
        return next(outputs)
    monkeypatch.setattr(model, 'request', request)
    payload = {} if operation == 'outline' else {'chapters': [{'chapter_id':'C1'}]}
    if recover:
        result = run_model(model, 'generate', operation, payload, model_validator(operation, lambda _: None))
        assert result == (outline() if operation == 'outline' else {'chapters': [chapter()]})
    else:
        with pytest.raises(AppError) as caught:
            run_model(model, 'generate', operation, payload, model_validator(operation, lambda _: None))
        assert caught.value.code == 'invalid_model_output'
    assert len(requests) == 2
    assert requests[1][-1]['role'] == 'user'


@pytest.mark.parametrize('operation', ['outline', 'chapters'])
def test_valid_fence_needs_no_repair(monkeypatch, operation):
    model, requests = configured(), []
    valid = json.dumps(outline()) if operation == 'outline' else model_content({'chapters':[chapter()]})
    async def request(messages, **kwargs):
        requests.append(messages)
        return '```' + ('json' if operation == 'outline' else 'markdown') + '\n' + valid + '\n```'
    monkeypatch.setattr(model, 'request', request)
    result = run_model(model, 'generate', operation, {} if operation == 'outline' else {'chapters':[{'chapter_id':'C1'}]}, model_validator(operation, lambda _: None))
    assert result == (outline() if operation == 'outline' else {'chapters':[chapter()]})
    assert len(requests) == 1


def test_invalid_json_or_reference_has_only_one_repair(monkeypatch):
    client = configured()
    coordinator = generation(client)
    bad = outline()
    bad["chapters"].append({**bad["chapters"][0], "start_anchor_ids": ["unknown"]})
    outputs = iter(['{}', json.dumps(bad)])
    calls = []
    async def request(messages, **kwargs):
        calls.append(len(messages))
        return next(outputs)
    monkeypatch.setattr(client, "request", request)
    payload = {"anchors": coordinator.anchor_payload(), "evidence": coordinator.evidence}
    with pytest.raises(AppError) as error:
        run_model(client, "generate", "outline", payload, model_validator("outline", lambda value: coordinator.validate("outline", payload, value)))
    assert error.value.code == "invalid_model_output" and calls == [2, 4]


@pytest.mark.parametrize("operation, label, budget", [("outline", "片段大纲", 4000),
    ("extract", "章节信息提取", 4000), ("chapters", "章节正文", 8000), ("overview", "整体概览", 2000)])
def test_truncation_error_identifies_operation_and_output_budget(monkeypatch, operation, label, budget):
    model, calls = configured(), []
    monkeypatch.setitem(model.settings.llm_output_tokens, operation, budget)
    async def request(messages, **kwargs):
        calls.append(kwargs["max_tokens"])
        raise AppError("model_output_truncated", "simulated length")
    monkeypatch.setattr(model, "request", request)
    with pytest.raises(AppError) as error:
        run_model(model, "generate", operation, ({"chapter": {"chapter_id": "C1"}} if operation == "extract" else {"chapters": [{"chapter_id": "C1"}]}), model_validator(operation, lambda value: None))
    assert error.value.code == "model_output_truncated" and label in error.value.message
    assert str(budget) in error.value.message and calls == [budget]


@pytest.mark.parametrize("operation", ["outline", "extract", "chapters", "overview"])
def test_each_request_combines_common_rules_with_only_its_stage_prompt(operation):
    from app.videos.prompts import SYSTEM_SUMMARY_PROMPT, VIDEO_INSTRUCTIONS
    model = configured()
    messages = model.messages(operation, {"material": "测试资料"})
    assert [message["role"] for message in messages] == ["system", "user"]
    assert SYSTEM_SUMMARY_PROMPT in messages[0]["content"]
    assert VIDEO_INSTRUCTIONS[operation] in messages[0]["content"]
    assert all(instruction not in messages[0]["content"] for key, instruction in VIDEO_INSTRUCTIONS.items() if key != operation)
    assert json.loads(messages[-1]["content"]) == {"material": "测试资料"}


@pytest.mark.parametrize("operation", ["chapters", "extract"])
@pytest.mark.parametrize("extracted", [False, True])
def test_writing_evidence_is_compact_without_changing_local_material(operation, extracted):
    model = configured()
    coordinator = generation(model)
    speech = coordinator.evidence[0]
    frame = {"id": "E7", "kind": "frame", "start_seconds": 0.5, "end_seconds": 0.5, "text": "画面原文"}
    data = {"chapter_id": "C1", "title": "主题", "core_question": "问题", "topics": ["知识"],
            "start_anchor_ids": ["E1"], "context": [frame]}
    if extracted:
        data.update(facts=[{"text": '知识'}], issues=[{
            "kind": "source_issue", "quote": "原始知识", "reason": "术语不清", "evidence_ids": ["E1"]}])
    else:
        data["primary"] = [speech, frame]
    payload = ({"chapters": [data, {**data, "chapter_id": "C2", "context": []}]} if operation == "chapters"
               else {"chapter": data})
    before = json.dumps(payload, ensure_ascii=False)
    cache = coordinator.path(operation, payload)
    messages = model.messages(operation, payload)
    sent = json.loads(messages[-1]["content"])
    if operation == "chapters":
        chapters = sent["chapters"]
        assert sent["context"] == ([{"chapter_id": "C1", "range_index": 0, "text": "画面原文"}] if extracted else [])
    else:
        chapters = [sent["chapter"]]
        assert "context" not in sent
    for sent_chapter in chapters:
        if extracted:
            assert "primary" not in sent_chapter
            assert sent_chapter["facts"] == data["facts"] and sent_chapter["issues"] == data["issues"]
        else:
            if operation == "chapters":
                assert sent_chapter["primary"] == "[M1] 原始知识\n> 画面原文"
            else:
                assert sent_chapter["primary"] == [
                    {"id": "E1", "kind": "speech", "text": "原始知识"},
                    {"id": "E7", "kind": "frame", "text": "画面原文", "nearby_speech_id": "E1"}]
        if operation == "chapters":
            assert "context" not in sent_chapter
        else:
            assert sent_chapter["context"] == ([{"id": "E7", "kind": "frame", "text": "画面原文"}] if extracted else [])
        assert {key: sent_chapter[key] for key in ("title", "core_question", "topics", "start_anchor_ids")} == {
            key: data[key] for key in ("title", "core_question", "topics", "start_anchor_ids")}
    assert json.dumps(payload, ensure_ascii=False) == before and coordinator.path(operation, payload) == cache
    assert speech["start_seconds"] == 0 and frame["end_seconds"] == 0.5
    assert model.messages(operation, payload) == messages
    full_messages = [*messages[:-1], {"role": "user", "content": before}]
    assert model.input_characters(operation, payload) < len(json.dumps(full_messages, ensure_ascii=False).encode("utf-8")) + 128


@pytest.mark.parametrize("operation", ["overview"])
def test_nonwriting_requests_preserve_evidence_and_anchor_times(operation):
    model = configured()
    coordinator = generation(model)
    payload = {"anchors": coordinator.anchor_payload(), "evidence": coordinator.evidence}
    assert json.loads(model.messages(operation, payload)[-1]["content"]) == payload


def test_planning_requests_and_repair_send_only_ids_and_cleaned_text(monkeypatch):
    operation = "outline"
    from copy import deepcopy
    model = configured()
    coordinator = generation(model)
    frame = {"id": "E7", "kind": "frame", "start_seconds": 0.5, "end_seconds": 0.5,
             "text": '画面原文：Ag+，保留符号、"引号"和\n换行。'}
    evidence = clean_detailed_evidence([coordinator.evidence[0], frame, *coordinator.evidence[1:]])
    payload = {"anchors": coordinator.anchor_payload(), "evidence": evidence}
    before, cache = deepcopy(payload), coordinator.path(operation, payload)
    good = outline()
    good["chapters"].append({**good["chapters"][0], "start_anchor_ids": ["E2"]})
    bad = deepcopy(good)
    bad["chapters"][1]["start_anchor_ids"] = ["unknown-boundary"]
    outputs, captured = iter([bad, good]), []
    async def post(self, url, **kwargs):
        captured.append(deepcopy(kwargs["json"]["messages"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(next(outputs))}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert run_model(model, "generate", operation, payload,
                     model_validator(operation, lambda value: coordinator.validate(operation, payload, value))) == good
    assert len(captured) == 2 and captured[1][:-2] == captured[0]
    assert captured[1][-2] == {"role": "assistant", "content": model_content(bad)}
    assert "unknown-boundary" in captured[1][-1]["content"]
    sent = json.loads(captured[0][-1]["content"])
    assert "anchors" not in sent
    identifiers = ["S1", "F1", "S2", "S3", "S4", "S5", "S6"]
    assert evidence[1]["text"] == frame["text"]
    sent_frame = '画面原文:Ag+,保留符号、"引号"和 换行。'
    assert sent["evidence"] == [{"id": identifier, "text": sent_frame if item["kind"] == "frame" else item["text"]}
                               for identifier, item in zip(identifiers, evidence, strict=True)]
    assert "start_seconds" not in captured[0][-1]["content"]
    assert "end_seconds" not in captured[0][-1]["content"]
    assert "ocr_texts" not in sent
    assert model.input_characters(operation, payload) == message_characters(captured[0])
    assert payload == before and coordinator.path(operation, payload) == cache
    assert [item["id"] for item in coordinator.anchors] == [f"E{i}" for i in range(1, 7)]
    assert coordinator.evidence[0]["start_seconds"] == 0
    invalid = deepcopy(good)
    invalid["chapters"][1]["start_anchor_ids"] = [frame["id"]]
    with pytest.raises(ValueError, match="invalid_boundary_anchor"):
        coordinator.validate(operation, payload, invalid)


def test_planning_repair_budget_counts_complete_messages(monkeypatch):
    model = configured()
    coordinator = generation(model)
    payload = {"anchors": coordinator.anchor_payload(), "evidence": [
        {**coordinator.evidence[0], "text": "原始中文材料" * 2000}]}
    outputs, captured = iter(["{}", json.dumps(outline(), ensure_ascii=False)]), []
    async def request(messages, **kwargs):
        captured.append(messages.copy())
        return next(outputs)
    monkeypatch.setattr(model, "request", request)
    assert len(json.dumps(model.messages("outline", payload), ensure_ascii=False).encode("utf-8")) > 24000
    assert run_model(model, "generate", "outline", payload,
                     model_validator("outline", lambda value: coordinator.validate("outline", payload, value))) == outline()
    assert len(captured) == 2 and model.input_characters("outline", payload) == message_characters(captured[0])


def test_outline_repair_requests_missing_anchors_when_the_previous_output_would_overflow(monkeypatch):
    from copy import deepcopy

    model = configured()
    coordinator = generation(model)
    payload = {"anchors": coordinator.anchor_payload(), "evidence": deepcopy(coordinator.evidence)}
    capacity = model.settings.llm_input_text_limit - 512
    payload["evidence"][0]["text"] += "甲" * (capacity - model.input_characters("outline", payload))
    good = outline()
    good["chapters"] += [{**good["chapters"][0], "start_anchor_ids": [identifier]} for identifier in ("E2", "E3")]
    bad = {**deepcopy(good), "video_summary": "上一轮的大纲" * 512}
    for chapter in bad["chapters"][1:]:
        chapter["start_anchor_ids"] = None
    outputs, requests = iter((bad, good)), []

    async def post(self, url, **kwargs):
        requests.append(kwargs["json"]["messages"])
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(next(outputs))}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    def validate(value):
        try:
            return coordinator.validate("outline", payload, value)
        except ValueError as error:
            raise ValueError(str(error) + ("很长的校验细节" * 100)) from error

    assert run_model(model, "generate", "outline", payload, model_validator("outline", validate)) == good
    assert len(requests) == model.calls == 2
    assert message_characters(requests[0]) == capacity
    assert requests[1][:-1] == requests[0]
    instruction = requests[1][-1]["content"]
    assert requests[1][-1]["role"] == "user" and "start_anchor_ids" in instruction
    assert capacity < message_characters(requests[1]) <= model.settings.llm_input_text_limit


@pytest.mark.parametrize("operation", ["chapters", "extract"])
def test_writing_http_requests_and_repair_share_compact_material(monkeypatch, operation):
    model = configured()
    coordinator = generation(model)
    data = {"chapter_id": "C1", "primary": coordinator.evidence[:2], "context": coordinator.evidence[2:3]}
    payload = {"chapters": [data]} if operation == "chapters" else {"chapter": data}
    good = ({"chapters": [chapter()]} if operation == "chapters" else {
        "facts": [{"text": '知识'}], "issues": []})
    outputs, captured = iter([{}, good]), []
    async def post(self, url, **kwargs):
        captured.append(json.loads(json.dumps(kwargs["json"]["messages"])))
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(next(outputs))}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert run_model(model, "generate", operation, payload,
                     model_validator(operation, lambda value: coordinator.validate(operation, payload, value))) == good
    assert len(captured) == 2
    assert captured[1][:-(1 if operation == "chapters" else 2)] == captured[0]
    if operation != "chapters":
        assert captured[1][-2] == {"role": "assistant", "content": model_content({})}
    assert "start_seconds" not in captured[0][-1]["content"] and "end_seconds" not in captured[0][-1]["content"]
    assert model.input_characters(operation, payload) == message_characters(captured[0])


@pytest.mark.parametrize("kinds", [("speech",), ("frame",), ("speech", "frame")])
def test_compact_generation_restores_times_exports_and_reuses_checkpoints(tmp_path, monkeypatch, kinds):
    from copy import deepcopy
    from app.videos.notes import notes_text
    model = configured()
    evidence = [{"id": f"real-{kind}", "kind": kind, "start_seconds": 2 + i,
                 "end_seconds": 4 if kind == "speech" else 2 + i, "text": f"{kind}原始文字"}
                for i, kind in enumerate(kinds)]
    before, requests = deepcopy(evidence), []
    coordinator = DetailedVideoGeneration("compact", model, model.settings, tmp_path, evidence, 10,
                                 asyncio.Event(), lambda: None, lambda stage: None, {})
    async def post(self, url, **kwargs):
        payload = json.loads(kwargs["json"]["messages"][-1]["content"])
        requests.append(payload)
        if "evidence" in payload:
            value = outline()
        elif "chapters" in payload:
            expected = {
                ("speech",): "[M1] speech原始文字",
                ("frame",): "[M1]\n> frame原始文字",
                ("speech", "frame"): "[M1] speech原始文字\n> frame原始文字",
            }
            assert payload["chapters"][0]["primary"] == expected[kinds]
            value = {"chapters": [{'chapter_id': 'C1', 'summary': '章节摘要', "markdown": "\n\n".join(item["text"] for item in evidence), "issues": []}]}
        else:
            value = {"title": "视频知识", "tags": [], "overview_paragraphs": ["主题导览"]}
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(value)}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    async def run():
        async with model:
            result = await coordinator.run()
            assert await coordinator.run() == result
            return result
    result = asyncio.run(run())
    assert len(requests) == model.calls == 3 and evidence == before
    assert "anchors" not in requests[0]
    assert requests[0]["evidence"] == [{"id": "F1" if item["kind"] == "frame" else "S1", "text": item["text"]}
                                        for item in coordinator.evidence]
    exported = notes_text("video.mp4", 10, result)
    chapter_result = result["chapters"][0]
    assert chapter_result["evidence_ids"] == [e["id"] for e in evidence]
    assert chapter_result["time_ranges"] == [{"start_seconds": 2, "end_seconds": 10}]
    for source in evidence:
        assert source["text"] in exported


@pytest.mark.parametrize("status,expected_calls", [(401, 1), (403, 1), (429, 3), (503, 3), (400, 1)])
def test_http_errors_are_bounded(monkeypatch, status, expected_calls):
    calls = []
    async def post(self, *args, **kwargs):
        calls.append(kwargs)
        return httpx.Response(status, request=httpx.Request("POST", "https://test.invalid"))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("app.analysis.llm.asyncio.sleep", no_delay)
    with pytest.raises(AppError):
        run_model(configured(), "request", [], max_tokens=1024)
    assert len(calls) == expected_calls


def test_timeout_is_bounded(monkeypatch):
    calls = []
    async def post(*args, **kwargs):
        calls.append(1)
        raise httpx.ReadTimeout("timeout")
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("app.analysis.llm.asyncio.sleep", no_delay)
    with pytest.raises(AppError) as error:
        run_model(configured(), "request", [], max_tokens=1024)
    assert error.value.code == "model_timeout"
    assert len(calls) == 3


def test_stream_ignores_reasoning_and_accepts_null_deltas():
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "不能成为总结", "content": None}}]},
        {"choices": []},
        {"choices": [{"delta": {"content": '{"ok":'}}]},
        {"choices": [{"delta": {"content": 'true}'}, "finish_reason": "stop"}]},
    ]
    response = httpx.Response(200, text="\n\n".join("data: " + json.dumps(c, ensure_ascii=False) for c in chunks) + "\n\ndata: [DONE]\n")
    assert run_model(configured(), "read_stream", response) == '{"ok":true}'


def test_stream_requires_completion_and_rejects_truncation():
    with pytest.raises(ValueError):
        run_model(configured(), "read_stream", httpx.Response(200, text='data: {"choices":[{"delta":{"content":"partial"}}]}\n'))
    with pytest.raises(AppError) as error:
        run_model(configured(), "read_stream", httpx.Response(200, text='data: {"choices":[{"finish_reason":"length"}]}\n'))
    assert error.value.code == "model_output_truncated"


def test_modelscope_stream_request_has_no_vendor_specific_options(monkeypatch):
    from contextlib import asynccontextmanager
    captured = []
    @asynccontextmanager
    async def stream(self, method, url, **kwargs):
        captured.append(kwargs["json"])
        yield httpx.Response(200, text='data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n')
    monkeypatch.setattr(httpx.AsyncClient, "stream", stream)
    assert run_model(ModelClient(Settings(llm_key="fake", free_tier_confirmed=True, llm_stream=True, llm_json_mode=False)), "request", [], max_tokens=1024) == "OK"
    assert "enable_thinking" not in captured[0]
    assert "response_format" not in captured[0]
    assert captured[0]["max_tokens"] == 1024


def test_evidence_aliases_keep_real_ids_out_of_model_payload():
    coordinator = generation(configured())
    assert [item["id"] for item in coordinator.evidence] == [f"E{i + 1}" for i in range(6)]
    assert "real-" not in json.dumps(coordinator.evidence)
    assert coordinator.original["E1"]["id"] == "real-0"


@pytest.mark.parametrize("variation", ["long_block", "long_summary", "many_references", "many_blocks"])
def test_chapter_writing_suggestions_do_not_trigger_repair(monkeypatch, variation):
    client = configured()
    coordinator = generation(client)
    draft = chapter()
    if variation == "long_block":
        draft["markdown"] = "字" * 600
    elif variation == "long_summary":
        draft["summary"] = "字" * 300
    elif variation == "many_blocks":
        draft["markdown"] = "\n\n".join([draft["markdown"]] * 8)
    else:
        draft["markdown"] = "\n\n".join(["- 项目"] * 15)
    output = {"chapters": [draft]}
    payload = {"chapters": [{"chapter_id": "C1", "primary": coordinator.evidence, "context": []}]}
    calls = []
    async def request(messages, **kwargs):
        calls.append(kwargs["max_tokens"])
        return model_content(output)
    monkeypatch.setattr(client, "request", request)
    result = run_model(client, "generate", "chapters", payload, model_validator("chapters", lambda value: coordinator.validate("chapters", payload, value)))
    assert result == output and calls == [OUTPUT_TOKENS["chapters"]]


@pytest.mark.parametrize("prompt", ["", "请保留过程和例子。", "按概念对比组织笔记，使用简短解释。"])
def test_saved_prompt_reaches_every_generation_stage(client, app, monkeypatch, prompt):
    from dataclasses import replace
    from app.settings.model_store import load_settings
    assert client.put("/api/v1/settings/model", json={"summary_prompt": prompt}).status_code == 200
    settings = load_settings(replace(app.state.pipeline.get_settings(), summary_prompt="不应使用此值"))
    model = ModelClient(replace(settings, llm_key="fake", free_tier_confirmed=True, llm_stream=False, llm_json_mode=True))
    coordinator = generation(model)
    captured = []
    outputs = iter([outline(), {"chapters": [chapter()]}, {"title": "知识", "tags": [], "overview_paragraphs": ["主题导览"]}])
    async def post(self, url, **kwargs):
        captured.append(kwargs["json"])
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(next(outputs))}}]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    payloads = {"outline": {"anchors": coordinator.anchor_payload(), "evidence": coordinator.evidence},
                "chapters": {"chapters": [{"chapter_id": "C1", "primary": coordinator.evidence}]},
                "overview": {"video_summaries": ["初稿"]}}
    for operation, payload in payloads.items():
        run_model(model, "generate", operation, payload, model_validator(operation, lambda value, op=operation, data=payload: coordinator.validate(op, data, value)))
    for operation, body in zip(payloads, captured, strict=True):
        messages = body["messages"]
        assert [m["role"] for m in messages] == (["system", "user", "user"] if prompt else ["system", "user"])
        assert body.get("response_format") == (None if operation == "chapters" else {"type": "json_object"})
        # 接口模式不是发送给模型的协议；只查解析所需的标记，不查 Schema 标题或其排版。
        if operation == "chapters":
            assert "<!-- chapter:" in messages[0]["content"]
        else:
            field = "start_anchor_ids" if operation == "outline" else "overview_paragraphs"
            assert f'"{field}"' in messages[0]["content"]
        if prompt:
            assert prompt in messages[1]["content"]
            assert prompt not in messages[0]["content"] and prompt not in messages[-1]["content"]
    assert json.loads(captured[-1]["messages"][-1]["content"]) == payloads["overview"]


@pytest.mark.parametrize("invalid", ["unexpected_body", "missing_title", "missing_tags"])
def test_overview_repairs_missing_fields_and_rejects_body(monkeypatch, invalid):
    model = configured()
    good = {"title": "视频主题", "tags": [], "overview_paragraphs": ["主题导览"]}
    bad = dict(good)
    if invalid == "unexpected_body":
        bad["blocks"] = []
    else:
        del bad["title" if invalid == "missing_title" else "tags"]
    outputs, calls = iter([bad, good]), []
    async def request(messages, **kwargs):
        calls.append(kwargs["max_tokens"])
        return json.dumps(next(outputs))
    monkeypatch.setattr(model, "request", request)
    assert run_model(model, "generate", "overview", {}, model_validator("overview", lambda value: None)) == good
    assert calls == [OUTPUT_TOKENS["overview"], OUTPUT_TOKENS["overview"]]


@pytest.mark.parametrize("variation", ["long_overview", "many_paragraphs", "long_title", "long_tag", "many_tags", "empty_tags"])
def test_overview_writing_suggestions_are_not_hard_limits(monkeypatch, variation):
    model = configured()
    output = {"title": "主题", "tags": ["知识"], "overview_paragraphs": ["简短概览"]}
    if variation == "long_overview":
        output["overview_paragraphs"] = ["长" * 241]
    elif variation == "many_paragraphs":
        output["overview_paragraphs"] *= 7
    elif variation == "long_title":
        output["title"] = "字" * 31
    elif variation == "long_tag":
        output["tags"] = ["字" * 21]
    elif variation == "many_tags":
        output["tags"] *= 9
    else:
        output["tags"] = []
    calls = []
    async def request(messages, **kwargs):
        calls.append(1)
        return json.dumps(output)
    monkeypatch.setattr(model, "request", request)
    assert run_model(model, "generate", "overview", {}, model_validator("overview", lambda value: None)) == output
    assert calls == [1]


def test_async_client_reused_and_usage_aggregated(monkeypatch):
    created = []
    original_client = httpx.AsyncClient
    async def respond(request):
        body = json.loads(request.content)
        payload = json.loads(body["messages"][-1]["content"])
        if "chapters" in payload:
            request_chapter = payload["chapters"][0]
            draft = chapter()
            draft["chapter_id"] = request_chapter["chapter_id"]
            output = {"chapters": [draft]}
        else:
            output = {"title": "主题", "tags": [], "overview_paragraphs": ["主题导览"]}
        await asyncio.sleep(0)
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(output)}}],
                                         "usage": {"prompt_tokens": 2, "completion_tokens": 1}})
    def client(**kwargs):
        value = original_client(transport=httpx.MockTransport(respond), **kwargs)
        created.append(value)
        return value
    monkeypatch.setattr(httpx, "AsyncClient", client)
    model = configured()
    coordinator = generation(model)
    async def scenario():
        async with model:
            await asyncio.gather(*(model.generate("chapters", {"chapters": [{"chapter_id": f"C{i}", "primary": [item]}]}, model_validator("chapters", lambda value: None))
                                  for i, item in enumerate(coordinator.evidence[:4])))
            await model.generate("overview", {"video_summaries": []}, model_validator("overview", lambda value: None))
    asyncio.run(scenario())
    assert len(created) == 1 and created[0].is_closed
    assert model.calls == model.usage_reports == 5 and model.usage == {"prompt_tokens": 10, "completion_tokens": 5}


@pytest.mark.parametrize("concurrency", [0, 5])
def test_section_concurrency_rejects_invalid_values(tmp_path, concurrency):
    with pytest.raises(ValueError, match="1～4"):
        Settings(data_dir=tmp_path / "data", llm_section_concurrency=concurrency).prepare()


@pytest.mark.parametrize("value,expected", [(None, 3), ("1", 1), ("4", 4)])
def test_section_concurrency_environment_default_and_override(value, expected):
    environment = dict(os.environ)
    environment.pop("LLM_SECTION_CONCURRENCY", None)
    if value is not None:
        environment["LLM_SECTION_CONCURRENCY"] = value
    result = subprocess.run([sys.executable, "-c", "from app.config import Settings; print(Settings().llm_section_concurrency)"],
                            env=environment, capture_output=True, text=True, check=True)
    assert int(result.stdout.strip()) == expected


@pytest.mark.parametrize("cancel", [False, True])
def test_async_client_closes_on_error_or_cancellation(monkeypatch, cancel):
    original_client = httpx.AsyncClient
    model = configured()
    async def scenario():
        entered = asyncio.Event()
        async def respond(request):
            entered.set()
            if cancel:
                await asyncio.Event().wait()
            return httpx.Response(403, text="denied")
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs))
        if cancel:
            async with model:
                request = asyncio.create_task(model.request([], max_tokens=1024))
                await entered.wait()
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
        else:
            with pytest.raises(AppError) as error:
                async with model:
                    await model.request([], max_tokens=1024)
            assert error.value.code == "model_access_denied"
        assert model.client.is_closed
    asyncio.run(scenario())
    assert model.calls == 1 and model.cancelled_calls == int(cancel)
    assert model.usage_reports == 0 and not model.active_requests


@pytest.mark.parametrize("phase", ["stream", "backoff", "provider-backoff", "unknown-backoff", "filter-backoff", "repair"])
def test_request_cancellation_covers_stream_backoff_and_schema_repair(monkeypatch, phase):
    from dataclasses import replace
    import time
    original_client = httpx.AsyncClient
    model = configured()
    model.settings = replace(model.settings, llm_stream=phase in {"stream", "provider-backoff", "unknown-backoff", "filter-backoff"})
    async def scenario():
        entered, closed = asyncio.Event(), asyncio.Event()
        class SlowStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
                entered.set()
                await asyncio.Event().wait()
            async def aclose(self):
                closed.set()
        async def respond(request):
            if phase == "stream":
                return httpx.Response(200, stream=SlowStream())
            if phase == "backoff":
                return httpx.Response(429)
            if phase == "provider-backoff":
                return httpx.Response(200, text='data: {"error":{"code":"Throttling.Aborted","message":"Too many requests."}}\n\n')
            if phase == "unknown-backoff":
                return httpx.Response(200, text='data: {"error":{"code":"unknown_error","message":"Provider detail."}}\n\n')
            if phase == "filter-backoff":
                return httpx.Response(200, text='data: {"error":{"code":"data_inspection_failed","message":"Output data may contain inappropriate content."}}\n\n')
            if model.calls == 1:
                return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}],
                                                "usage": {"prompt_tokens": 7, "completion_tokens": 2}})
            entered.set()
            await asyncio.Event().wait()
        async def backoff(delay):
            assert delay == 3
            entered.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs))
        if phase in {"backoff", "provider-backoff", "unknown-backoff", "filter-backoff"}:
            monkeypatch.setattr("app.analysis.llm.asyncio.sleep", backoff)
        async with model:
            request = asyncio.create_task(model.generate("overview", {}, model_validator("overview", lambda value: None)))
            await asyncio.wait_for(entered.wait(), 2)
            tick = time.monotonic()
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(request, 2)
            assert time.monotonic() - tick < 2
        assert model.client.is_closed and not model.active_requests
        if phase == "stream":
            assert closed.is_set()
    asyncio.run(scenario())
    assert model.calls == (2 if phase == "repair" else 1)
    assert model.cancelled_calls == (0 if phase in {"backoff", "provider-backoff", "unknown-backoff", "filter-backoff"} else 1)
    assert model.usage_reports == (1 if phase == "repair" else 0)
    assert model.usage == ({"prompt_tokens": 7, "completion_tokens": 2} if phase == "repair"
                           else {"prompt_tokens": 0, "completion_tokens": 0})


@pytest.mark.parametrize("concurrency", [1, 4])
@pytest.mark.parametrize("marker", ["Throttling.ServiceOverloaded", "Throttling.Aborted", "unknown_error", "data_inspection_failed"])
def test_provider_retries_keep_pool_concurrency_and_save_successes(monkeypatch, tmp_path, concurrency, marker):
    from contextlib import asynccontextmanager
    from dataclasses import replace
    model = configured()
    model.settings = replace(model.settings, llm_section_concurrency=concurrency)
    coordinator = generation(model)
    coordinator.folder = tmp_path
    for item in coordinator.evidence:
        item["text"] = item["id"]
    attempts, active, peak = {}, 0, 0
    original_sleep = asyncio.sleep
    @asynccontextmanager
    async def response(self, client, payload):
        nonlocal active, peak
        material = json.loads(payload["messages"][-1]["content"])
        identifier = material["evidence"][0]["text"]
        attempts[identifier] = attempts.get(identifier, 0) + 1
        active += 1
        peak = max(peak, active)
        try:
            await original_sleep(0)
            message = ("Output data may contain inappropriate content." if marker == "data_inspection_failed"
                       else "Too many requests.")
            body = ({"error": {"code": marker, "message": message}}
                    if attempts[identifier] == 1 and identifier in {"E1", "E2"} else
                    {"choices": [{"message": {"content": json.dumps(outline_result(identifier))}}],
                     "usage": {"prompt_tokens": 2, "completion_tokens": 1}})
            yield httpx.Response(200, json=body)
        finally:
            active -= 1
    monkeypatch.setattr(ModelClient, "response", response)
    monkeypatch.setattr("app.analysis.llm.asyncio.sleep", no_delay)
    jobs = [("outline", outline_payload([item])) for item in coordinator.evidence]
    async def scenario():
        async with model:
            results = await coordinator.pool(jobs)
            calls = model.calls
            assert await coordinator.pool(jobs) == results
            assert model.calls == calls
            return results
    results = asyncio.run(scenario())
    assert active == 0 and peak == concurrency
    assert attempts == {item["id"]: (2 if item["id"] in {"E1", "E2"} else 1) for item in coordinator.evidence}
    assert [value["video_summary"] for value in results] == [item["id"] for item in coordinator.evidence]
    assert len(list(tmp_path.glob("blocks-v6-outline-*.json"))) == len(jobs)
    assert model.calls == len(jobs) + 2 and model.usage_reports == len(jobs)
    assert model.usage == {"prompt_tokens": 2 * len(jobs), "completion_tokens": len(jobs)}
    assert model.client.is_closed and not model.active_requests


def test_cumulative_stream_usage_is_counted_once_per_http_attempt(monkeypatch):
    model = configured()
    from dataclasses import replace
    model.settings = replace(model.settings, llm_stream=True)
    original_client = httpx.AsyncClient
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            values = ({"prompt_tokens": "10", "completion_tokens": 2}, {"prompt_tokens": 10, "completion_tokens": 2},
                      {"completion_tokens": "5", "prompt_tokens": False}, {"completion_tokens": "bad"})
            for index, usage in enumerate(values):
                value = {"choices": [{"delta": {"content": "answer" if not index else ""}, "finish_reason": "stop"}],
                         "usage": usage}
                yield f"data: {json.dumps(value)}\n\n".encode()
            yield b"data: [DONE]\n\n"
    async def respond(request):
        return httpx.Response(200, stream=Stream())
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs))
    assert run_model(model, "request", [], max_tokens=1024) == "answer"
    assert model.calls == model.usage_reports == 1
    assert model.usage == {"prompt_tokens": 10, "completion_tokens": 5}


@pytest.mark.parametrize("document", [False, True], ids=["video", "document"])
@pytest.mark.parametrize("stream", [False, True], ids=["nonstream", "stream"])
def test_json_repair_preserves_answer_and_messages_without_reasoning(monkeypatch, document, stream):
    from copy import deepcopy
    from app.documents.model import DocumentModelClient
    good = {"title": "主题", "tags": [], "overview_paragraphs": ["材料导览"]}
    bad = '```json\n{"title":"上次回答"}\n```'
    outputs, requests = iter([bad, json.dumps(good, ensure_ascii=False)]), []
    def respond(request):
        body = json.loads(request.content)
        requests.append(deepcopy(body["messages"]))
        answer = next(outputs)
        if stream:
            chunks = [{"choices": [{"delta": {"reasoning_content": "不发送的推理"}}]},
                      {"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]}]
            return httpx.Response(200, text="".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n")
        return httpx.Response(200, json={"choices": [{"message": {"content": answer, "reasoning_content": "不发送的推理"}, "finish_reason": "stop"}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    cls = DocumentModelClient if document else ModelClient
    model = cls(Settings(llm_key="fake", llm_stream=stream, summary_prompt="保留重点", llm_request_interval_seconds=0))
    assert run_model(model, "generate", "overview", {"material": "原材料"}, model_validator("overview", lambda value: None)) == good
    assert model.calls == len(requests) == 2
    assert requests[1][:-2] == requests[0]
    assert requests[1][-2] == {"role": "assistant", "content": bad}
    assert requests[1][-1]["role"] == "user" and "overview_paragraphs" in requests[1][-1]["content"]
    assert "不发送的推理" not in json.dumps(requests, ensure_ascii=False)


@pytest.mark.parametrize("document", [False, True], ids=["video", "document"])
@pytest.mark.parametrize("extra", [0, -1], ids=["exact-limit", "one-character-over"])
def test_json_repair_budget_counts_previous_answer_before_request(monkeypatch, extra, document):
    from app.documents.model import DocumentModelClient

    model = configured()
    if document:
        model = DocumentModelClient(model.settings)
    model.settings.llm_request_interval_seconds = 0
    payload = {"material": "原材料"}
    good = {"title": "已修正", "tags": [], "overview_paragraphs": ["概览"]}
    invalid = {**good, "title": "错误", "overview_paragraphs": ["上一轮正文" * 1000]}
    bad = json.dumps(invalid, ensure_ascii=False)
    requests, counts = [], []
    def respond(request):
        requests.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"choices": [{"message": {"content": bad if len(requests) == 1 else json.dumps(good)}, "finish_reason": "stop"}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    def validate(value):
        if value["title"] == "错误":
            raise ValueError("wrong_title")

    # 从宽松预算的实际请求取提示长度；旧回答的有效文字由本样本独立计量。
    run_model(type(model)(model.settings), "generate", "overview", payload, validate)
    first, full_repair = requests
    limit = (message_characters(first) + len(full_repair[-1]["content"])
             + len(invalid["title"]) + len(invalid["overview_paragraphs"][0]))
    model.settings.llm_input_text_limit = limit + extra
    requests.clear()
    model.before_request = lambda: counts.append(1)
    if not extra or not document:
        assert run_model(model, "generate", "overview", payload, validate) == good
        assert model.calls == len(counts) == len(requests) == 2
        initial, repair = requests
        assert json.loads(initial[-1]["content"]) == payload
        assert repair[-1]["role"] == "user" and "wrong_title" in repair[-1]["content"]
        if extra:
            assert repair[:-1] == initial
            assert message_characters(repair) <= model.settings.llm_input_text_limit
        else:
            assert repair[:-1] == [*initial, {"role": "assistant", "content": bad}]
            assert message_characters(repair) == limit
    else:
        with pytest.raises(AppError) as error:
            run_model(model, "generate", "overview", payload, validate)
        assert error.value.code == "model_input_budget"
        assert model.calls == len(counts) == len(requests) == 1


@pytest.mark.parametrize("first_anchor", ["E1", "E2"], ids=["first", "same-time"])
def test_outline_boundaries_use_visible_material_and_are_validated_locally(tmp_path, monkeypatch, first_anchor):
    model = configured()
    evidence = [
        {"id": "frame", "kind": "frame", "text": "第一章标题", "start_seconds": 62, "end_seconds": 62},
        {"id": "details", "kind": "frame", "text": "同一时刻的画面文字", "start_seconds": 62, "end_seconds": 63},
        {"id": "repeat", "kind": "frame", "text": "同一时刻的画面文字", "start_seconds": 64, "end_seconds": 64},
        {"id": "speech", "kind": "speech", "text": "随后讲解", "start_seconds": 66, "end_seconds": 69},
        {"id": "later", "kind": "speech", "text": "下一部分", "start_seconds": 72, "end_seconds": 74},
    ]
    coordinator = DetailedVideoGeneration("boundaries", model, model.settings, tmp_path, evidence, 90,
        asyncio.Event(), lambda: None, lambda stage: None, {})
    coordinator.range_start = 60
    payload = {"evidence": coordinator.evidence, "anchors": coordinator.anchor_payload(),
               "context": {"video_summary": "前段导览", "writing_strategy": WRITING_STRATEGY, "chapters": [
                   {"title": "前段主题", "core_question": "前段问题", "topics": ["前段要点"]}]}}
    value, captured = outline(), []
    first_chapter = value["chapters"][0]
    value["chapters"].append({**first_chapter, "title": "随后讲解", "start_anchor_ids": ["E4"]})
    first_chapter["start_anchor_ids"] = [first_anchor]

    async def request(messages, **kwargs):
        captured.append(messages)
        return model_content(value)

    monkeypatch.setattr(model, "request", request)
    result = run_model(model, "generate", "outline", payload, lambda output: coordinator.validate("outline", payload, output))
    assert len(captured) == 1
    assert "start_anchor_ids" in captured[0][0]["content"]
    sent = json.loads(captured[0][-1]["content"])
    assert "anchors" not in sent
    assert [item["id"] for item in coordinator.evidence] == ["E1", "E2", "E4", "E5"]
    assert coordinator.original["E3"]["id"] == "repeat"
    assert sent["evidence"] == [{"id": identifier, "text": item["text"]} for identifier, item in
                                zip(("F1", "F2", "S1", "S2"), coordinator.evidence, strict=True)]
    assert result["chapters"] == value["chapters"]
    chapters = coordinator.assign(result)
    assert [(chapter["start_seconds"], chapter["end_seconds"]) for chapter in chapters] == [(62, 66), (66, 90)]
    for identifier in ["previous", "unknown", "E3"]:
        invalid = {**result, "chapters": [result["chapters"][0], {**result["chapters"][1], "start_anchor_ids": [identifier]}]}
        with pytest.raises(ValueError, match="invalid_boundary_anchor"):
            coordinator.validate("outline", payload, invalid)
    for identifiers in [("E1", "E2"), ("E1", "E4", "E4")]:
        invalid = {**result, "chapters": [{**first_chapter, "start_anchor_ids": [identifier]} for identifier in identifiers]}
        with pytest.raises(ValueError, match="conflicting_boundary_anchor"):
            coordinator.validate("outline", payload, invalid)
