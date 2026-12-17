from .fakes import model_validator
from app.analysis.budgets import message_characters
import asyncio
from copy import deepcopy
import json

import httpx
import pytest

from app.videos.detailed import DetailedVideoGeneration
from app.videos.model import ModelClient
from app.videos.prompts import CHAPTER_MODE_INSTRUCTIONS
from app.videos.model_input import clean_detailed_evidence, find_source_quote, pack_chapter_material
from app.videos.concise import payload_for
from app.config import Settings
from app.errors import AppError
from .fakes import run_model, model_content, WRITING_STRATEGY


MATERIAL_PUNCTUATION = str.maketrans("：，；", ":,;")


def materials():
    common = "终点前：Ag+与SCN−形成白色沉淀，操作时应保持规定的酸度。\r\n"
    return [{"id": f"E{i + 1}", "kind": "frame", "start_seconds": i, "end_seconds": i,
             "text": common * 4 + f"AgCl / AgC1；1-{i + 1}mL；Fe3+；0；第{i + 1}次。\n"}
            for i in range(4)]


def test_deduplication_preserves_speech_and_distinct_ocr_values_across_the_timeline():
    evidence = materials()
    speech = {"id": "S1", "kind": "speech", "start_seconds": 0, "end_seconds": 0,
              "text": evidence[0]["text"]}
    timeline = [evidence[0], speech, *evidence[1:]]
    before = deepcopy(timeline)
    records = clean_detailed_evidence(timeline)
    assert [item["id"] for item in records] == ["S1", "E2", "E3", "E4"]
    assert records[0] == speech
    expected = {
        "E2": evidence[1]["text"].splitlines()[-1],
        "E3": evidence[2]["text"].splitlines()[-1],
        "E4": evidence[3]["text"].splitlines()[-1],
    }
    assert {item["id"]: item["text"] for item in records if item["kind"] == "frame"} == expected
    assert timeline == before and clean_detailed_evidence(timeline) == records
    assert sum(len(item["text"]) for item in records) < sum(len(item["text"]) for item in timeline)


def test_identical_frames_are_removed_but_repeated_matrix_rows_in_one_frame_remain():
    text = "矩阵计算过程如下\n1 0 0\n1 0 0\n0 1 0"
    evidence = [{"id": f"E{i}", "kind": "frame", "text": text, "start_seconds": i, "end_seconds": i}
                for i in range(2)]
    assert clean_detailed_evidence(evidence) == [{**evidence[0], "source_ids": ["E0", "E1"],
                                                   "source_end_seconds": 1}]
    unique = [evidence[0], {**evidence[1], "text": "矩阵计算的新步骤\n1 0 0\n0 0 1"}]
    assert clean_detailed_evidence(unique) == unique


def test_chapter_packing_does_not_repeat_ocr_cleaning_on_its_context():
    frame = {"id": "E1", "kind": "frame", "text": "这里是完整的主要画面材料", "start_seconds": 0, "end_seconds": 0}
    payload = {"primary": [frame], "context": [{**frame, "id": "S1", "kind": "speech"}]}
    sent, context_texts, sources = pack_chapter_material(payload)
    assert sent == {"primary": f"[M1]\n> {frame['text']}"}
    assert context_texts == [frame["text"]]
    assert sources == {"M1": [frame]}


def subtitle_materials():
    subtitle = "每轮结束之后需要重新检查所有坦克的位置以及基地剩余的生命值" * 8
    return [
        {"id": "S1", "kind": "speech", "start_seconds": 0, "end_seconds": 10,
         "text": "现在说明游戏规则：" + subtitle + "。注意 Fe2+ 与 0.1mL。"},
        {"id": "F1", "kind": "frame", "start_seconds": 5, "end_seconds": 5,
         "text": "积分表：A 14；B 12\n" + subtitle + "\n注意 Fe3+ 与 0.01mL。AgCl / AgC1。"},
    ]


@pytest.mark.parametrize("operation", ["extract", "concise"])
def test_reappearing_screen_label_is_sent_with_nearby_speech(operation):
    def item(identifier, kind, start, end, text):
        return {"id": identifier, "kind": kind, "start_seconds": start, "end_seconds": end, "text": text}

    evidence = [
        item("E1", "speech", 0, 2, "开场提到了 DeepSeek"),
        item("E2", "frame", 20, 20, "DeepSeek"),
        item("E3", "frame", 20.4, 20.4, "DeepSeek"),
        item("E4", "frame", 125.567, 125.567, "DeepSeek"),
        item("E5", "speech", 126, 128.04, "我那不是打个比方嘛"),
    ]
    payload = ({"chapter": {"primary": clean_detailed_evidence(evidence), "context": []}}
               if operation == "extract" else payload_for("视频", evidence, []))
    model = ModelClient(Settings())
    messages = model.messages(operation, payload)
    sent = json.loads(messages[-1]["content"])
    records = sent.get("chapter", sent)["primary"]

    assert [row["id"] for row in records] == ["E1", "E2", "E4", "E5"]
    assert records[1] == {"id": "E2", "kind": "frame", "text": "DeepSeek"}
    assert records[2] == {"id": "E4", "kind": "frame", "text": "DeepSeek", "nearby_speech_id": "E5"}
    assert records[3]["text"] == evidence[-1]["text"]
    assert model.input_characters(operation, payload) == message_characters(messages)


def test_screen_text_reappearing_after_a_different_frame_is_kept():
    evidence = [{"id": f"E{i}", "kind": "frame", "text": text, "start_seconds": i * 0.5,
                 "end_seconds": i * 0.5}
                for i, text in enumerate(("DeepSeek", "Claude", "DeepSeek"))]
    assert clean_detailed_evidence(evidence) == evidence


def test_repeated_slide_body_is_compacted_while_labels_and_new_values_are_kept():
    repeated = "本节介绍不同情况下如何选择合适的实验条件。\n这里整理了实验之前需要确认的所有准备工作。"
    first = {"id": "E1", "kind": "frame", "start_seconds": 0, "end_seconds": 0,
             "text": f"DeepSeek\n{repeated}\n试剂用量是0.1毫升"}
    later = {**first, "id": "E2", "start_seconds": 10, "end_seconds": 10,
             "text": f"DeepSeek\n{repeated}\n试剂用量是0.01毫升"}
    assert clean_detailed_evidence([first, later]) == [
        {**first, "source_ids": ["E1", "E2"], "source_end_seconds": 10},
        {**later, "text": "DeepSeek\n试剂用量是0.01毫升"}]


def test_ocr_filtered_as_speech_can_reappear_outside_that_speech():
    text = "这里介绍新版本与旧版本的主要差异"
    spoken = {"id": "S1", "kind": "speech", "text": text, "start_seconds": 0, "end_seconds": 2}
    frame = {"id": "E1", "kind": "frame", "text": text, "start_seconds": 1.5, "end_seconds": 1.5}
    later = {**frame, "id": "E2", "start_seconds": 30, "end_seconds": 30}
    assert clean_detailed_evidence([spoken, frame, later]) == [spoken, later]


def test_short_screen_label_is_kept_when_the_same_name_is_spoken():
    evidence = [
        {"id": "S1", "kind": "speech", "text": "这个问题刚才也问过 DeepSeek", "start_seconds": 0, "end_seconds": 2},
        {"id": "E1", "kind": "frame", "text": "DeepSeek", "start_seconds": 1, "end_seconds": 1},
    ]
    assert clean_detailed_evidence(evidence) == evidence


def test_nearby_speech_can_be_a_long_segment_overlapping_a_shorter_segment():
    evidence = [
        {"id": "S1", "kind": "speech", "start_seconds": 0, "end_seconds": 15, "text": "较长的语音"},
        {"id": "S2", "kind": "speech", "start_seconds": 3, "end_seconds": 4, "text": "较短的语音"},
        {"id": "E1", "kind": "frame", "start_seconds": 9, "end_seconds": 9, "text": "仅画面可见"},
    ]
    payload = {"chapter": {"primary": evidence[2:], "context": evidence[:2]}}
    sent = json.loads(ModelClient(Settings()).messages("extract", payload)[-1]["content"])
    assert sent["chapter"]["primary"][-1]["nearby_speech_id"] == "S1"


@pytest.mark.parametrize("operation", ["chapters", "extract", "concise"])
def test_duplicate_subtitle_is_removed_instead_of_encoded(operation):
    evidence = subtitle_materials()
    chapter = {"chapter_id": "C1", "primary": clean_detailed_evidence(evidence), "context": []}
    payload = ({"chapters": [chapter]} if operation == "chapters" else
               {"chapter": chapter} if operation == "extract" else payload_for("视频", evidence, []))
    before = deepcopy(payload)
    sent = json.loads(ModelClient(Settings()).messages(operation, payload)[-1]["content"])
    assert "ocr_texts" not in sent
    records = (sent["chapters"][0] if operation == "chapters" else sent.get("chapter", sent))["primary"]
    table = "积分表:A 14;B 12"
    detail = "注意 Fe3+ 与 0.01mL。AgCl / AgC1。"
    if operation == "chapters":
        assert records.splitlines() == [f"[M1] {evidence[0]['text']}", f"> {table} {detail}"]
    else:
        speech, frame = records
        assert speech["text"] == evidence[0]["text"]
        assert frame["text"] == f"{table} {detail}"
    assert payload == before


@pytest.mark.parametrize("operation", ["outline", "chapters", "extract"])
def test_sent_plain_text_matches_actual_request_budget(operation):
    original = subtitle_materials()
    evidence = clean_detailed_evidence(original)
    chapter = {"chapter_id": "C1", "start_seconds": 0, "end_seconds": 10,
               "primary": evidence, "context": []}
    payload = ({"evidence": evidence, "anchors": [{"id": "S1", "start_seconds": 0}]} if operation == "outline" else
               {"chapters": [chapter]} if operation == "chapters" else {"chapter": chapter})
    before = deepcopy(payload)
    model = ModelClient(Settings())
    messages = model.messages(operation, payload)
    sent = json.loads(messages[-1]["content"])
    assert "ocr_texts" not in sent
    records = sent["evidence"] if operation == "outline" else (
        sent["chapters"][0] if operation == "chapters" else sent["chapter"])["primary"]
    if operation == "chapters":
        assert records.startswith(f"[M1] {evidence[0]['text']}\n> ")
        text_length = len(records)
        assert message_characters(messages[-1:]) == text_length
    else:
        assert all(isinstance(item["text"], str) for item in records)
        assert [(item["id"], item["text"]) for item in records] == [
            (item["id"], item["text"].translate(MATERIAL_PUNCTUATION).replace("\n", " ")
             if item["kind"] == "frame" else item["text"])
            for item in evidence]
        text_length = sum(len(item["text"]) for item in records)
    assert "start_seconds" not in json.dumps(sent) and "end_seconds" not in json.dumps(sent)
    assert payload == before
    assert model.input_characters(operation, payload) == message_characters(messages)
    assert text_length < sum(len(item["text"]) for item in original)


def test_similar_subtitles_are_not_deleted_and_speech_is_unchanged_without_ocr():
    evidence = subtitle_materials()
    assert clean_detailed_evidence(evidence[:1]) == evidence[:1]
    evidence[0]["text"] = "坦克每轮最多发射十四枚炮弹并减少基地十点生命值。"
    evidence[1]["text"] = "坦克每轮最多发射十五枚炮弹并减少基地十二点生命值。"
    before = deepcopy(evidence)
    assert clean_detailed_evidence(evidence) == before


def test_caption_punctuation_is_ignored_but_formula_and_decimal_differences_remain():
    speech = "第十回合地图中间刷出星星往后每二十回合刷一批。实验结果 Fe2+ 与 0.1mL。"
    evidence = [{"id": "S1", "kind": "speech", "start_seconds": 0, "end_seconds": 2, "text": speech},
                {"id": "E1", "kind": "frame", "start_seconds": 1, "end_seconds": 1,
                 "text": "第十回合，地图中间刷出星星，往后每二十回合刷一批\n实验结果 Fe3＋ 与 0．01mL。\n实验结果 Fe2＋ 与 0．1mL。"}]
    cleaned = clean_detailed_evidence(evidence)
    assert cleaned == [
        evidence[0], {**evidence[1], "text": "实验结果 Fe3＋ 与 0．01mL。"}]
    sent, _, _ = pack_chapter_material({"primary": cleaned})
    assert [line for line in sent["primary"].splitlines() if line.startswith("> ")] == [
        "> 实验结果 Fe3+ 与 0.01mL。",
    ]


@pytest.mark.parametrize("operation", ["chapters", "extract"])
def test_actual_requests_budget_and_repair_use_deduplicated_material(tmp_path, monkeypatch, operation):
    model = ModelClient(Settings(llm_key="fake", free_tier_confirmed=True, llm_stream=False,
                                 summary_prompt="保留实验条件"))
    model.material_dir = tmp_path / "materials"
    evidence = materials()
    coordinator = DetailedVideoGeneration("compressed", model, model.settings, tmp_path, evidence, 10,
                                 asyncio.Event(), lambda: None, lambda stage: None, {})
    chapter = {"chapter_id": "C1", "primary": coordinator.evidence[:3], "context": coordinator.evidence[3:]}
    payload = {"chapters": [chapter]} if operation == "chapters" else {"chapter": chapter}
    before, path = deepcopy(payload), coordinator.path(operation, payload)
    good = ({"chapters": [{'chapter_id': 'C1', 'summary': '摘要', "markdown": '材料内容', "issues": []}]} if operation == "chapters" else
        {"facts": [{"text": '材料内容'}], "issues": []})
    outputs, requests = iter([{}, good]), []
    async def post(self, url, **kwargs):
        requests.append(deepcopy(kwargs["json"]["messages"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(next(outputs))}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    value = run_model(model, "generate", operation, payload, model_validator(operation, lambda output: coordinator.validate(operation, payload, output)))
    assert value == good and len(requests) == 2
    assert requests[1][:-(1 if operation == "chapters" else 2)] == requests[0]
    if operation != "chapters":
        assert requests[1][-2] == {"role": "assistant", "content": model_content({})}
    sent = json.loads(requests[0][-1]["content"])
    saved = list(model.material_dir.glob("*.json"))
    assert len(saved) == 1 and json.loads(saved[0].read_text("utf-8")) == sent
    sent_chapter = sent["chapters"][0] if operation == "chapters" else sent["chapter"]
    expected_frames = [evidence[0]["text"].strip().replace("\r\n", "\n")]
    expected_frames.extend(row["text"].splitlines()[-1] for row in evidence[1:])
    assert [item["text"] for item in coordinator.evidence] == expected_frames
    assert list(coordinator.original.values()) == evidence
    sent_frames = [text.translate(MATERIAL_PUNCTUATION).replace("\n", " ") for text in expected_frames]
    if operation == "chapters":
        assert sent["context"] == [{"chapter_id": "C1", "range_index": 0, "text": sent_frames[3]}]
        assert sent_chapter == {
            "chapter_id": "C1",
            "primary": f"[M1]\n> {sent_frames[0]}\n> {sent_frames[1]}\n[M2]\n> {sent_frames[2]}",
        }
    else:
        frames = [{"id": item["id"], "kind": "frame", "text": text}
                  for item, text in zip(evidence, sent_frames, strict=True)]
        assert sent_chapter == {"chapter_id": "C1", "primary": frames[:3], "context": frames[3:]}
    assert model.input_characters(operation, payload) == message_characters(requests[0])
    assert payload == before and coordinator.path(operation, payload) == path






def test_input_budget_uses_deduplicated_material_and_reserves_repair(tmp_path):
    model = ModelClient(Settings())
    evidence = subtitle_materials()
    coordinator = DetailedVideoGeneration("budget", model, model.settings, tmp_path, evidence, 10,
                                 asyncio.Event(), lambda: None, lambda stage: None, {})
    payload = {"video_summary": "当前片段主题", "chapters": [{"chapter_id": "C1", "primary": coordinator.evidence, "context": []}]}
    compressed_size = model.input_characters("chapters", payload)
    original = {**payload, "chapters": [{**payload["chapters"][0], "primary": evidence}]}
    full_size = model.input_characters("chapters", original)
    assert compressed_size < full_size
    model.settings.llm_input_text_limit = compressed_size + model.repair_input_reserve
    assert coordinator.fits("chapters", payload)
    model.settings.llm_input_text_limit -= 1
    assert not coordinator.fits("chapters", payload)


def timed_record(identifier, kind, start, end, text):
    return {"id": identifier, "kind": kind, "start_seconds": start, "end_seconds": end, "text": text}


@pytest.mark.parametrize("operation", ["chapters", "extract", "concise"])
@pytest.mark.parametrize(("ocr", "speech", "retained"), [
    ("这次测量所需的样品质量为10", "这次测量所需的样品质量为100", True),
    ("这次测量所需的样品质量为10", "这次测量所需的样品质量为10.0", True),
    ("这次测量所需的样品质量为10", "这次测量所需的样品质量为10%", True),
    ("这次测量所需的样品质量为10", "这次测量所需的样品质量为10 mL", True),
    ("这次测量所需的样品体积为10", "这次测量所需的样品体积为10毫升", True),
    ("这次测量所需的样品体积为10 mL", "这次测量所需的样品体积为10 mL/min", True),
    ("0.5 V 是这次实验的参考电压", "电压显示为 - 0.5 V 是这次实验的参考电压", True),
    ("这次测量所需的样品体积为10 mL", "实验条件：这次测量所需的样品体积为10 mL。", False),
    ("本次实验生成的沉淀主要含有AgCl", "本次实验生成的沉淀主要含有AgClO", True),
    ("请把反应容器放在常温油浴中缓慢搅拌", "请把反应容器放在常温水浴中缓慢搅拌", True),
])
def test_sent_ocr_preserves_differences_from_speech(operation, ocr, speech, retained):
    frame = timed_record("F1", "frame", 1, 2, ocr)
    records = [timed_record("S1", "speech", 0, 3, speech), frame]
    chapter = {"primary": clean_detailed_evidence(records), "context": []}
    payload = ({"chapters": [chapter]} if operation == "chapters" else
               {"chapter": chapter} if operation == "extract" else payload_for("视频", records, []))
    before = deepcopy(payload)
    sent = json.loads(ModelClient(Settings()).messages(operation, payload)[-1]["content"])
    if operation == "chapters":
        visible = [line for line in sent["chapters"][0]["primary"].splitlines() if line.startswith("> ")]
        assert visible == ([f"> {ocr}"] if retained else [])
    else:
        visible = [item["text"] for item in sent.get("chapter", sent)["primary"] if item["kind"] == "frame"]
        assert visible == ([ocr] if retained else [])
    assert payload == before


@pytest.mark.parametrize("operation", ["outline", "chapters", "extract", "concise"])
def test_numeric_ocr_rows_stay_separate_in_requests(operation):
    first_line = "这次测量所需的样品质量为5"
    frame = timed_record("F1", "frame", 1, 2, f"{first_line}\r\n12")
    records = [timed_record("S1", "speech", 0, 3, f"{first_line}12"), frame]
    cleaned = clean_detailed_evidence(records)
    chapter = {"primary": cleaned, "context": []}
    payload = {"outline": {"evidence": cleaned}, "chapters": {"chapters": [chapter]},
               "extract": {"chapter": chapter}, "concise": payload_for("视频", records, [])}[operation]
    model = ModelClient(Settings())
    messages = model.messages(operation, payload)
    sent = json.loads(messages[-1]["content"])
    expected = f"{first_line} 12"
    if operation == "chapters":
        assert f"> {expected}" in sent["chapters"][0]["primary"].splitlines()
    else:
        rows = sent["evidence"] if operation == "outline" else sent.get("chapter", sent)["primary"]
        assert rows[-1]["text"] == expected
    assert model.input_characters(operation, payload) == message_characters(messages)
    assert frame["text"] == f"{first_line}\r\n12"


def test_source_quote_requires_the_original_ocr_line_boundary():
    source = timed_record("F1", "frame", 1, 2, "电压（V）\r\n5\r\n12")
    assert find_source_quote("512", [source]) is None
    assert find_source_quote("5 12", [source]) is None
    assert find_source_quote("5\r\n12", [source]) == "5\n12"
    assert find_source_quote("电压(V)\n5", [source]) == "电压(V)\n5"


@pytest.mark.parametrize("operation", ["chapters", "extract", "concise"])
def test_ocr_normalizes_symbols_before_deduplication_and_sending(operation):
    original = "（提示）ＡｇＳＣＮ会吸附Ag＋，用１．５ｍＬ试剂处理AgCl。"
    corrected = "(提示)ＡｇＳＣＮ会吸附Ag+,用１.５ｍＬ试剂处理AgCl。"
    new_line = "观察溶液颜色的变化。"
    different_term = corrected.replace("AgCl", "AgC1").replace("会吸附", "会及附")
    changed_quantity = corrected.replace("１.５", "１５")
    changed_charge = corrected.replace("Ag+", "Ag-")
    records = [
        timed_record(f"E{index}", "frame", index, index, text)
        for index, text in enumerate((original, f"{corrected}\n{new_line}",
                                      different_term, changed_quantity, changed_charge))
    ]
    before = deepcopy(records)
    chapter = {"chapter_id": "C1", "primary": clean_detailed_evidence(records), "context": []}
    payload = ({"chapters": [chapter]} if operation == "chapters" else
               {"chapter": chapter} if operation == "extract" else payload_for("视频", records, []))

    sent = json.loads(ModelClient(Settings()).messages(operation, payload)[-1]["content"])
    if operation == "chapters":
        lines = [line.removeprefix("> ") for line in sent["chapters"][0]["primary"].splitlines()
                 if line.startswith("> ")]
    else:
        lines = [row["text"] for row in sent.get("chapter", sent)["primary"]]
    assert lines == [corrected, new_line, different_term, changed_quantity, changed_charge]
    assert records == before


def test_cleaning_normalizes_sentence_marks_and_keeps_distinct_formulas():
    exclamation = "仔细观察实验现象！继续翻到下一页。"
    reread = exclamation.replace("！", "!")
    formulas = ("取AgCl₂样品继续观察。", "取AgCl2样品继续观察。")
    records = [timed_record(f"E{index}", "frame", index, index, text)
               for index, text in enumerate((exclamation, reread, *formulas))]

    cleaned = clean_detailed_evidence(records)
    assert cleaned == [{**records[0], "source_ids": ["E0", "E1"],
                        "source_end_seconds": 1}, *records[2:]]
    sent, _, sources = pack_chapter_material({"primary": cleaned})

    assert sent["primary"].splitlines() == [
        "[M1]", f"> {reread}", f"> {formulas[0]}", f"> {formulas[1]}",
    ]
    assert sources == {"M1": cleaned}


def test_clipped_ocr_keeps_the_fragment_when_the_complete_line_is_in_another_chapter():
    original = timed_record("E1", "frame", 0, 2, "加入硝基苯试剂并充分搅拌，观察沉淀的转化")
    clipped = timed_record("E2", "frame", 3, 3, "观察沉淀的转化")
    following = {**original, "id": "E3", "start_seconds": 5, "end_seconds": 6}
    hints = {"E2": [[0, "E1", "E3"]]}

    sent, _, sources = pack_chapter_material({"primary": [original, clipped, following], "clipped_lines": hints})
    assert "> 观察沉淀的转化" not in sent["primary"].splitlines()
    assert sources["M1"] == [original, following]
    assert "clipped_lines" not in sent

    sent, _, sources = pack_chapter_material({"start_seconds": 3, "primary": [clipped, following],
                                             "context": [original], "clipped_lines": hints})
    assert sent["primary"].startswith("[M1]\n> 观察沉淀的转化\n")
    assert sources["M1"] == [clipped, following]


def test_globally_covered_clip_keeps_its_independent_label_and_uses_no_stale_hint(tmp_path):
    part = "观察沉淀的转化"
    whole = f"加入硝基苯试剂并充分搅拌，{part}"
    caption = "请大家看一下这个实验。"
    raw = [timed_record("voice", "speech", 0, 8, caption),
           timed_record("first", "frame", 1, 1, whole),
           timed_record("clip", "frame", 2, 2, f"{caption}\n{part}\nGrok"),
           timed_record("last", "frame", 3, 3, whole)]
    model = ModelClient(Settings())
    flow = DetailedVideoGeneration("clip", model, model.settings, tmp_path, raw, 8, asyncio.Event(),
                                   lambda: None, lambda _: None, {}, clipped_lines={"clip": [(1, "first", "last")]})
    assert next(item for item in flow.evidence if item["id"] == "E3")["text"] == "Grok"
    assert not flow.clipped_lines
    chapter = {"primary": flow.evidence, "context": [], "start_seconds": 0, "end_seconds": 8}
    sent, _, _ = pack_chapter_material({**chapter, "clipped_lines": flow.chapter_clips(chapter)})
    assert "> Grok" in sent["primary"].splitlines()
    early = {**chapter, "end_seconds": 2.5,
             "primary": [item for item in chapter["primary"] if item["id"] != "E4"]}
    early_sent, _, _ = pack_chapter_material({**early, "clipped_lines": flow.chapter_clips(early)})
    assert f"> {whole.translate(MATERIAL_PUNCTUATION)}" in early_sent["primary"].splitlines()
    assert "> Grok" in early_sent["primary"].splitlines()


def test_chapter_context_is_plain_timeline_text_and_crossing_frames_are_citable():
    context = [
        timed_record("E1", "speech", 41, 44, "接上前文"),
        timed_record("E2", "speech", 44, 46, "前一条说明"),
        timed_record("E3", "frame", 46, 56, "旧画面\n画面补充"),
        timed_record("E4", "speech", 48, 51, "接着说完"),
        timed_record("E5", "frame", 51, 64, "章首还在显示"),
        timed_record("E6", "frame", 55, 80, "跨过整章的标题"),
    ]
    chapter = {"start_seconds": 60, "end_seconds": 70, "context": context,
               "primary": [timed_record("E7", "speech", 60, 65, "本章原话")]}
    before = deepcopy(chapter)
    sent, context_texts, sources = pack_chapter_material(chapter)
    crossing_text = "> 章首还在显示\n> 跨过整章的标题"
    assert sent == {"primary": f"[M1] 本章原话\n{crossing_text}"}
    assert context_texts == ["接上前文 前一条说明\n旧画面 画面补充\n接着说完"]
    assert sources == {"M1": [*chapter["primary"], context[4], context[5]]}
    assert chapter == before

    extracted = {key: value for key, value in chapter.items() if key != "primary"}
    extracted["facts"] = [{"text": "本章事实"}]
    sent_after_extract, extracted_context, _ = pack_chapter_material(extracted)
    assert sent_after_extract["facts"] == extracted["facts"]
    assert sent_after_extract["primary"] == f"[M1]\n{crossing_text}"
    assert extracted_context == context_texts


def test_chapter_material_separates_silence_and_overlapping_speech_and_keeps_frame_order():
    primary = [
        timed_record("E1", "speech", 0, 10, "  开场原话  "),
        timed_record("E2", "frame", 9, 65, "Claude"),
        timed_record("E3", "speech", 20, 25, "第一条说明"),
        timed_record("E4", "frame", 55, 55, "短时标牌"),
        timed_record("E5", "speech", 55, 60, "第一块末句"),
        timed_record("E6", "speech", 61, 65, "第二块原话"),
        timed_record("E7", "frame", 80, 90, "独立画面"),
        timed_record("E8", "speech", 100, 165, "超过一分钟的单条语音"),
        timed_record("E9", "speech", 160, 162, "仍从新块开始"),
        timed_record("E10", "frame", 161, 162, "Claude"),
    ]
    context = [timed_record("E11", "speech", 0, 10, "本章前文"), primary[1]]
    chapter = {"primary": primary, "context": context}
    before = deepcopy(chapter)
    sent, context_texts, sources = pack_chapter_material(chapter)
    assert sent == {
        "primary": "\n".join([
            "[M1] 开场原话", "> Claude", "[M2] 第一条说明",
            "[M3] 第一块末句 第二块原话", "> 短时标牌", "[M4]", "> 独立画面",
            "[M5] 超过一分钟的单条语音", "[M6] 仍从新块开始", "> Claude",
        ]),
    }
    assert context_texts == ["本章前文"]
    assert {key: [item["id"] for item in group] for key, group in sources.items()} == {
        "M1": ["E1", "E2"], "M2": ["E3"], "M3": ["E5", "E6", "E4"],
        "M4": ["E7"], "M5": ["E8"], "M6": ["E9", "E10"],
    }
    assert chapter == before


def test_chapter_material_groups_frames_after_the_same_fragment_in_time_order():
    records = [
        timed_record("E1", "speech", 0, 6, "第一句"),
        timed_record("E2", "frame", 1, 5, "画面甲"),
        timed_record("E3", "frame", 2, 4, "画面乙"),
    ]
    sent, _, _ = pack_chapter_material({"primary": records})
    assert sent["primary"] == "[M1] 第一句\n> 画面甲\n> 画面乙"


def test_chapter_material_links_frame_visible_after_a_speech_gap_to_following_speech():
    records = [
        timed_record("E1", "speech", 10, 12, "停顿前的话"),
        timed_record("E2", "frame", 15, 19, "过渡画面"),
        timed_record("E3", "speech", 18, 20, "停顿后的话"),
    ]
    sent, _, _ = pack_chapter_material({"primary": records})
    assert sent["primary"] == "[M1] 停顿前的话\n[M2] 停顿后的话\n> 过渡画面"


def test_cleaning_keeps_labels_and_changed_values_with_speech_from_the_whole_timeline():
    first, second = "这一段已经完整讲过", "后面的条件和限制"
    number = "实验要求体积精确保持在 0.01mL"
    frame_text = f"{first}，{second}\nClaude\n{number}\n{number.replace('0.01', '0.1')}\n条件变化时保持 Fe3+ 而非 Fe2+"
    primary = [
        timed_record("E1", "frame", 0, 10, frame_text),
        timed_record("E2", "speech", 2, 3, first),
        timed_record("E3", "speech", 3, 4, second),
        timed_record("E4", "speech", 4, 5, "Claude"),
        timed_record("E5", "speech", 5, 6, number),
        timed_record("E6", "frame", 8, 10, "仅在章前口播中出现的完整条件说明"),
    ]
    context = [timed_record("E7", "speech", 8, 9, primary[-1]["text"])]
    cleaned = clean_detailed_evidence([*primary[:-1], *context, primary[-1]])
    cleaned_frame = {**primary[0], "text": f"Claude\n{number.replace('0.01', '0.1')}\n条件变化时保持 Fe3+ 而非 Fe2+"}
    assert cleaned == [cleaned_frame, *primary[1:-1], *context]
    sent, context_texts, sources = pack_chapter_material({"primary": cleaned[:-1], "context": cleaned[-1:]})
    assert sent["primary"].splitlines() == [
        f"[M1] {first} {second} Claude {number}",
        f"> Claude {number.replace('0.01', '0.1')} 条件变化时保持 Fe3+ 而非 Fe2+",
    ]
    assert context_texts == [context[0]["text"]] and sources["M1"] == [*primary[1:-1], cleaned_frame]


def test_cleaning_matches_exact_prose_across_visual_line_breaks():
    outside = "这句话只出现在相邻的语音块里。"
    quantity = "试验要求把溶液浓度保持在0.01"
    visual = "附加提醒是先保存副本。"
    different = "这份补充资料可以帮助橙理完整的复习笔记。"
    long_line = "我们还要提前核对每份申请所需要提交的全部"
    frame = timed_record("E4", "frame", 60, 62,
                         "本章、需要说明怎样\n整理这份原始材料。\n"
                         f"{long_line}\n证明材料。\n"
                         f"{different}{visual}\n"
                         f"{quantity}\n能仅凭画面判定整道题目的答案。\n{outside}")
    chapter = {"primary": [
        timed_record("E1", "speech", 60, 60.5, "本章需要说明怎样"),
        timed_record("E2", "speech", 60.5, 61, "整理这份原始材料"),
        timed_record("E3", "speech", 61, 62, long_line + "证明材料。"),
        frame,
        timed_record("E5", "speech", 87, 89, "这份补充资料可以帮助整理完整的复习笔记。"
                     f"{quantity}2。不能仅凭画面判定整道题目的答案。"),
        timed_record("E6", "speech", 91, 92, outside),
    ]}
    before = deepcopy(chapter)
    cleaned = clean_detailed_evidence(chapter["primary"])
    cleaned_frame = {**frame, "text": f"{different}{visual}\n{quantity}\n能仅凭画面判定整道题目的答案。\n{outside}"}
    assert cleaned == [*chapter["primary"][:3], cleaned_frame, *chapter["primary"][4:]]
    sent, _, sources = pack_chapter_material({"primary": cleaned})
    assert [line for line in sent["primary"].splitlines() if line.startswith("> ")] == [
        f"> {different}{visual} {quantity} 能仅凭画面判定整道题目的答案。 {outside}",
    ]
    assert sources["M1"] == [*cleaned[:3], cleaned_frame] and chapter == before


def test_cleaning_uses_the_speech_block_where_the_frame_appears():
    first = "这里已经讲清楚如何核对整份原始材料。"
    following = "下一步会讲解怎样提交最后的复习笔记。"
    crossing = timed_record("E3", "frame", 58, 64, f"{first}\n{following}")
    gap = timed_record("E4", "frame", 60, 60, following)
    records = [
        timed_record("E1", "speech", 0, 4, first),
        timed_record("E2", "speech", 57, 59, "第一部分到这里结束。"),
        crossing,
        gap,
        timed_record("E5", "speech", 61, 66, following),
        timed_record("E6", "frame", 62, 63, following),
    ]
    cleaned = clean_detailed_evidence(records)
    cleaned_crossing = {**crossing, "text": first}
    assert cleaned == [*records[:2], cleaned_crossing, records[4]]
    sent, _, sources = pack_chapter_material({"primary": cleaned})
    assert [line for line in sent["primary"].splitlines() if line.startswith("> ")] == [
        f"> {first}",
    ]
    assert sources == {"M1": [records[0]], "M2": [records[1], cleaned_crossing], "M3": [records[4]]}


def test_cleaning_removes_spoken_short_phrases_and_continuous_repeated_sentences():
    age = "你的儿子今年十五岁。"
    first = timed_record("E2", "frame", 1, 1, age)
    label = timed_record("E3", "frame", 1.5, 2, "牢大")
    extra = timed_record("E6", "frame", 3, 3, age + "画面另有一条提醒。")
    later = timed_record("E8", "frame", 8, 8, age)
    records = [
        timed_record("E1", "speech", 0, 2.3, "你的儿子今年15岁"),
        first,
        label,
        timed_record("E4", "frame", 2, 2, age + "有点早熟，成"),
        timed_record("E5", "speech", 2.3, 4, "有点早熟成绩不错"),
        extra,
        timed_record("E7", "frame", 3.5, 4, "有点早熟，成绩不错。"),
        later,
        timed_record("E9", "speech", 9, 10, "最近在了解这项内容"),
    ]
    before = deepcopy(records)
    cleaned = clean_detailed_evidence(records)
    cleaned_extra = {**extra, "text": "画面另有一条提醒。"}
    first = {**first, "source_ids": ["E2", "E4", "E6"], "source_end_seconds": 3}
    assert cleaned == [records[0], first, label, records[4], cleaned_extra, later, records[-1]]
    sent, _, sources = pack_chapter_material({"primary": cleaned})
    assert [line for line in sent["primary"].splitlines() if line.startswith("> ")] == [
        f"> {age}", "> 牢大", "> 画面另有一条提醒。", f"> {age}",
    ]
    assert sources == {"M1": [records[0], records[4], first, label, cleaned_extra], "M2": [records[-1], later]}
    assert records == before and "你的儿子今年15岁" in sent["primary"]


def test_cleaning_deduplicates_identical_formula_lines_and_keeps_value_changes():
    formula = "入1-3mL硝基苯，使其包裹在AgCl沉淀表面"
    changed = formula.replace("1-3mL", "1-5mL")
    first = timed_record("E2", "frame", 1, 3, formula)
    clipped = timed_record("E3", "frame", 4, 6, f"{formula}\n观察沉淀转化")
    different = timed_record("E4", "frame", 6, 7, changed)
    later = timed_record("E5", "frame", 11, 12, formula)
    records = [timed_record("E1", "speech", 0, 15, "接着看这里的实验条件"), first, clipped, different, later]
    before = deepcopy(records)

    cleaned = clean_detailed_evidence(records)
    assert cleaned == [records[0], {**first, "source_ids": ["E2", "E3"], "source_end_seconds": 6},
                       {**clipped, "text": "观察沉淀转化"}, different, later]
    sent, _, sources = pack_chapter_material({"primary": cleaned})

    assert [line for line in sent["primary"].splitlines() if line.startswith("> ")] == [
        f"> {formula.replace('，', ',')}", "> 观察沉淀转化",
        f"> {changed.replace('，', ',')}", f"> {formula.replace('，', ',')}",
    ]
    assert sources == {"M1": cleaned}
    assert records == before


def test_chapter_material_finishes_the_explanation_across_one_minute_and_keeps_the_example():
    records = [
        timed_record("E1", "speech", 0, 59, "已经匹配的部分是ABAB，最长的相等前后缀都是AB，下一个字符"),
        timed_record("E2", "speech", 59, 63, "失配了就从第三个字符继续比较"),
        timed_record("E3", "frame", 60, 62, "前缀 ab = 后缀 ab"),
        timed_record("E4", "speech", 63.24, 67, "手算时看前五个字符的最长相等"),
        timed_record("E5", "frame", 65, 67, "ABABA → ABA"),
        timed_record("E6", "speech", 67, 70, "前后缀长度再加一"),
    ]
    sent, _, sources = pack_chapter_material({"primary": records, "writing_mode": "知识讲解"})
    assert sent["primary"].splitlines() == [
        "[M1] 已经匹配的部分是ABAB，最长的相等前后缀都是AB，下一个字符 失配了就从第三个字符继续比较",
        "> 前缀 ab = 后缀 ab", "[M2] 手算时看前五个字符的最长相等 前后缀长度再加一", "> ABABA → ABA",
    ]
    assert sources == {"M1": records[:3], "M2": [records[3], records[5], records[4]]}


def test_short_pauses_keep_unfinished_clauses_and_isolated_cues_with_the_explanation():
    parts = ["先观察终点颜色变化" * 4, "指示剂的作用", "此时溶液中的离子会和这个", "试剂发生反应", "最终可以观察到颜色的变化"]
    starts = [0, 1.3, 2.6, 4, 5]
    records = [timed_record(f"E{i}", "speech", t, t + 1, part)
               for i, (t, part) in enumerate(zip(starts, parts))]
    sent, _, sources = pack_chapter_material({"primary": records})
    assert sent["primary"] == "[M1] " + " ".join(parts)
    assert sources == {"M1": records}


def test_chapter_material_uses_topic_and_length_when_subtitles_have_no_pause():
    parts = ["甲" * 55, "另一位同学的例子", "乙" * 180, "丙" * 50, "短尾句"]
    records = [timed_record(f"E{i}", "speech", i, i + 1, text) for i, text in enumerate(parts)]
    sent, _, sources = pack_chapter_material({"primary": records})
    assert sources == {"M1": records[:1], "M2": records[1:3], "M3": records[3:]}
    assert sent["primary"].endswith(parts[-2] + " 短尾句")
    short = [timed_record("E1", "speech", 0, 1, "甲" * 180), timed_record("E2", "speech", 1, 2, "结论")]
    assert pack_chapter_material({"primary": short})[2] == {"M1": short}


def test_short_screen_labels_only_split_comparisons_and_stay_with_their_speech():
    records = [
        timed_record("E1", "speech", 0, 2, "第一次回答"),
        timed_record("E2", "frame", 1, 2, "Claude"),
        timed_record("E3", "speech", 2, 4, "第二种回答"),
        timed_record("E4", "frame", 2, 3, "GPT"),
        timed_record("E5", "speech", 4, 6, "补充说明"),
        timed_record("E6", "frame", 5, 6, "Claude"),
    ]
    sent, _, sources = pack_chapter_material({"primary": records, "writing_mode": "多对象比较"})
    assert sent["primary"] == "[M1] 第一次回答\n> Claude\n[M2] 第二种回答\n> GPT\n[M3] 补充说明\n> Claude"
    assert sources == {"M1": records[:2], "M2": records[2:4], "M3": records[4:]}
    sent, _, _ = pack_chapter_material({"primary": records, "writing_mode": "知识讲解"})
    assert sent["primary"] == "[M1] 第一次回答 第二种回答 补充说明\n> Claude\n> GPT\n> Claude"


def test_last_result_follows_speech_but_distant_silent_frames_form_a_separate_group():
    records = [
        timed_record("E1", "speech", 0, 12, "代入后得到以下结果"),
        timed_record("E2", "frame", 15, 17, "结果为 24"),
        timed_record("E3", "frame", 35, 40, "练习题"),
    ]
    sent, _, sources = pack_chapter_material({"primary": records})
    assert sent["primary"] == "[M1] 代入后得到以下结果\n> 结果为 24\n[M2]\n> 练习题"
    assert sources == {"M1": records[:2], "M2": records[2:]}


def test_chapter_material_only_groups_complete_frames_when_no_speech_is_available():
    records = [
        {"id": "E1", "kind": "frame", "text": "完整画面" * 60},
        {"id": "E2", "kind": "frame", "text": "独立公式"},
        {"id": "E3", "kind": "frame", "text": "  "},
    ]
    sent, _, sources = pack_chapter_material({"primary": records})
    assert sent["primary"] == f"[M1]\n> {records[0]['text']}\n[M2]\n> 独立公式"
    assert sources == {"M1": [records[0]], "M2": [records[1]]}
    assert pack_chapter_material({"primary": []}) == ({"primary": ""}, [""], {})


def test_mixed_group_retains_all_exact_matches_and_excludes_other_records(tmp_path):
    records = [
        timed_record("spoken", "speech", 0, 2, "建议用量为10mL"),
        timed_record("shown", "frame", 1, 2, "体积：10mL"),
        timed_record("other", "speech", 2, 4, "另一项读数为0.1mL"),
    ]
    model = ModelClient(Settings())
    flow = DetailedVideoGeneration("quotes", model, model.settings, tmp_path, records, 5,
                                   asyncio.Event(), lambda: None, lambda _: None, {})
    chapter = {"chapter_id": "C1", "primary": flow.evidence, "context": []}
    issues = [{"kind": "source_issue", "evidence_ids": ["M1"], "reason": "读数待核对", "quote": quote}
              for quote in ("10mL", "体积:10mL", "0.1mL")]
    result = flow.validate("chapters", {"chapters": [chapter]}, {"chapters": [
        {"chapter_id": "C1", "summary": "摘要", "markdown": "正文", "issues": issues}]})
    grounded = asyncio.run(flow.source_issues([chapter], result["chapters"]))
    assert [item["evidence_ids"] for item in grounded] == [["spoken", "shown"], ["shown"], ["other"]]


def test_chapter_aliases_resolve_before_partial_checkpoints_and_stay_stable_on_repair(tmp_path, monkeypatch):
    model = ModelClient(Settings(llm_key="fake", free_tier_confirmed=True, llm_stream=False))
    evidence = [
        timed_record("first", "speech", 0, 2, "甲先解释第一问"),
        timed_record("first-label", "frame", 3, 5, "甲的名牌"),
        timed_record("second", "speech", 3, 6, "甲再解释第二问"),
        timed_record("third", "speech", 100, 102, "乙先解释第三问"),
        timed_record("second-label", "frame", 101, 102, "乙的名牌"),
    ]
    coordinator = DetailedVideoGeneration("aliases", model, model.settings, tmp_path, evidence, 120,
                                          asyncio.Event(), lambda: None, lambda stage: None, {})
    chapters = [{"chapter_id": "C1", "writing_mode": "案例归纳", "primary": coordinator.evidence[:3], "context": []},
                {"chapter_id": "C2", "writing_mode": "事件分析", "primary": coordinator.evidence[3:], "context": []}]
    payload = {"chapters": chapters}
    sent, snapshots = [], []

    def issue(alias, quote):
        return {"kind": "source_issue", "quote": quote, "evidence_ids": [alias],
                "reason": "等待核对", "critical": True}

    async def post(self, url, **kwargs):
        messages = kwargs["json"]["messages"]
        request = json.loads(next(message["content"] for message in reversed(messages)
                                  if message["role"] == "user" and message["content"].startswith("{")))
        if "repairs" in request:
            assert request["repairs"][0]["evidence_ids"] == ["E1", "E3", "E2"]
            value = {"repairs": [{"chapter_id": "C1", "block_index": 1, "quote": "甲再解释第二问"}]}
        else:
            sent.append(request["chapters"])
            first = len(sent) == 1
            assert (CHAPTER_MODE_INSTRUCTIONS["案例归纳"] in messages[0]["content"]) == first
            assert CHAPTER_MODE_INSTRUCTIONS["事件分析"] in messages[0]["content"]
            if not first:
                snapshots.append(json.loads(coordinator.body_path(chapters[0]).read_text(encoding="utf-8")))
            issues = [issue("M1", "甲再解释第二问"),
                      {**issue("M1", "甲先解释第一问 甲再解释第二问"), "reason": "跨句引文"},
                      issue("M1", "甲的名牌")] if first else [issue("M1", "乙的名牌")]
            value = {"chapters": [{"chapter_id": "C1" if first else "C2", "summary": "摘要",
                                   "markdown": "正文", "issues": issues}]}
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(value)}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    async def run():
        async with model:
            result = await coordinator.pool([("chapters", payload)])
            assert await coordinator.pool([("chapters", payload)]) == result
            return await coordinator.source_issues(chapters, result[0]["chapters"])

    issues = asyncio.run(run())
    assert len(sent) == 2 and sent[1] == sent[0][1:]
    assert [chapter["primary"] for chapter in sent[0]] == [
        "[M1] 甲先解释第一问 甲再解释第二问\n> 甲的名牌",
        "[M1] 乙先解释第三问\n> 乙的名牌",
    ]
    assert [item["evidence_ids"] for item in snapshots[0]["issues"]] == [["E3"], ["E1", "E3", "E2"], ["E2"]]
    assert [item["evidence_ids"] for item in issues] == [["second"], ["second"], ["first-label"], ["second-label"]]
    assert issues[1]["quote"] == "甲再解释第二问"


@pytest.mark.parametrize("operation", ["chapters", "extract"])
@pytest.mark.parametrize("extracted", [False, True])
def test_writing_budget_counts_all_transmitted_content(operation, extracted):
    chapter = {"chapter_id": "C" * 2000, "start_seconds": 100, "end_seconds": 200,
               "title": "本章", "core_question": "问题", "topics": ["主题甲", "主题乙"],
               "start_anchor_ids": ["E" * 2000],
               "previous_chapter_outline": {"title": "前章", "core_question": "前问", "topics": ["前提"]},
               "context": [{"id": "context", "kind": "speech", "text": "前一分钟原文"}]}
    chapter["facts" if extracted else "primary"] = [{"id": "source", "kind": "speech", "text": "本章原文"}]
    chapter["issues"] = [{"quote": "原文", "reason": "疑问", "evidence_ids": ["E" * 2000]}]
    payload = {"chapters": [chapter]} if operation == "chapters" else {"chapter": chapter}
    payload["video_title"] = "视频标题" * 1000
    payload["video_summary"] = "当前片段导览"
    payload["writing_strategy"] = WRITING_STRATEGY
    model = ModelClient(Settings(summary_prompt="用户要求" * 10000))
    expected = message_characters(model.messages(operation, payload))
    assert model.input_characters(operation, payload) == expected
    assert len(json.dumps(model.messages(operation, payload), ensure_ascii=False).encode()) > 24000
    if operation == "chapters":
        without_context = {**payload, "chapters": [{**chapter, "context": []}]}
        assert expected - model.input_characters(operation, without_context) == len("前一分钟原文")
        payload["chapters"].append(deepcopy(chapter))
        assert model.input_characters(operation, payload) == message_characters(model.messages(operation, payload))
        assert model.input_characters(operation, payload) > expected


@pytest.mark.parametrize("operation", ["chapters", "extract"])
def test_writing_repair_uses_character_budget_at_exact_boundary(monkeypatch, operation):
    model = ModelClient(Settings(llm_key="fake", free_tier_confirmed=True, llm_stream=False))
    chapter = {"chapter_id": "C1", "title": "主题", "core_question": "问题", "topics": ["概念"],
               "primary": [{"id": "E1", "kind": "speech", "text": "中文原始材料" * 1000}], "context": []}
    payload = {"chapters": [chapter]} if operation == "chapters" else {"chapter": chapter}
    payload["video_summary"] = "当前片段主题导览"
    payload["writing_strategy"] = WRITING_STRATEGY
    model.settings.llm_input_text_limit = model.input_characters(operation, payload)
    good = ({"chapters": [{"chapter_id": "C1", "summary": "摘要", "markdown": "正文", "issues": []}]} if operation == "chapters" else
            {"facts": [{"text": "内容"}], "issues": []})
    outputs, requests = iter([{}, good]), []
    async def request(messages, **kwargs):
        requests.append(deepcopy(messages))
        return model_content(next(outputs))
    monkeypatch.setattr(model, "request", request)
    with pytest.raises(AppError) as error:
        run_model(model, "generate", operation, payload, model_validator(operation, lambda value: value))
    assert error.value.code == "model_input_budget"
    assert len(requests) == 1
    assert json.loads(requests[0][-1]["content"])["video_summary"] == payload["video_summary"]



def test_outline_counts_every_record_and_ocr_line_separator_during_repair(monkeypatch):
    model = ModelClient(Settings(llm_key="fake", free_tier_confirmed=True, llm_stream=False))
    evidence = materials()
    evidence.append({"id": "S1", "kind": "speech", "start_seconds": 0, "end_seconds": 1,
                     "text": "对比 Fe2+、Fe3+，\n注意 0.1 与 0.01 的区别。"})
    evidence = clean_detailed_evidence([evidence[0], evidence[-1], *evidence[1:-1]])
    payload = {"anchors": [{"id": "S1", "start_seconds": 0}], "evidence": evidence,
               "context": {"video_summary": "前段概述", "writing_strategy": WRITING_STRATEGY, "chapters": [
                   {"title": "前段主题", "core_question": "前段问题", "topics": ["前段要点"]}]}}
    before = deepcopy(payload)
    good = {"content_type": "课程或教材", "writing_strategy": WRITING_STRATEGY, "chapters": [{"title": "滴定", "core_question": "如何操作", "topics": ["反应与条件"],
                           "writing_mode": "知识讲解", "start_anchor_ids": ["S1"]}], "video_summary": "介绍滴定。"}
    outputs, requests = iter([{}, good]), []
    async def post(self, url, **kwargs):
        requests.append(deepcopy(kwargs["json"]["messages"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(next(outputs))}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert run_model(model, "generate", "outline", payload, model_validator("outline", lambda output: None)) == good
    assert len(requests) == 2 and requests[1][:-2] == requests[0]
    assert requests[1][-2] == {"role": "assistant", "content": model_content({})}
    sent = json.loads(requests[0][-1]["content"])
    assert "ocr_texts" not in sent
    assert "anchors" not in sent
    assert sent == {"context": payload["context"], "evidence": [
        {"id": identifier, "text": item["text"].translate(MATERIAL_PUNCTUATION).replace("\r\n", "\n").replace("\n", " ")
         if item["kind"] == "frame" else item["text"]}
        for identifier, item in zip(("F1", "S1", "F2", "F3", "F4"), evidence, strict=True)]}
    overhead = model.input_characters("outline", {"evidence": [], "context": payload["context"]})
    assert model.input_characters("outline", payload) == message_characters(requests[0])
    assert message_characters(requests[0]) == overhead + sum(len(item["text"]) for item in sent["evidence"])
    assert payload == before


@pytest.mark.parametrize("repair_quote", [False, True])
def test_ocr_deduplication_preserves_citation_time_exports_and_successful_checkpoints(tmp_path, monkeypatch, repair_quote):
    from app.videos.notes import notes_text, notes_markdown
    evidence = materials()
    label = "AgCl / AgC1;1-4mL;Fe3+;0;第4次。 5 12"
    raw_quote = "AgCl ／\r\nAgC1"
    sent_quote = "AgCl /\nAgC1"
    evidence[-1]["text"] = evidence[-1]["text"].replace("AgCl / AgC1", raw_quote) + "5\r\n12"
    before = deepcopy(evidence)
    model = ModelClient(Settings(llm_key="fake", free_tier_confirmed=True, llm_stream=False))
    model.material_dir = tmp_path / "note-materials" / "roundtrip"
    coordinator = DetailedVideoGeneration("roundtrip", model, model.settings, tmp_path, evidence, 10,
                                 asyncio.Event(), lambda: None, lambda stage: None, {})
    requests = []
    async def post(self, url, **kwargs):
        sent = json.loads(kwargs["json"]["messages"][-1]["content"])
        requests.append(sent)
        if "evidence" in sent:
            assert sent["evidence"][-1] == {"id": "F4", "text": label}
            value = {"content_type": "课程或教材", "writing_strategy": WRITING_STRATEGY, "chapters": [{"title": "滴定", "core_question": "如何操作", "topics": ["反应与条件"],
                                   "writing_mode": "知识讲解", "start_anchor_ids": ["E1"]}], "video_summary": "介绍滴定。"}
        elif "chapters" in sent:
            assert sent["chapters"][0]["primary"].endswith(f"\n> {label}")
            quote = "512" if repair_quote else sent_quote
            value = {"chapters": [{'chapter_id': 'C1', 'summary': '摘要', "markdown": '**实验条件**：1-4mL。', "issues": [{'kind': 'source_issue', 'quote': quote, 'reason': '字母不清', 'evidence_ids': ['M2']}]}]}
        elif "repairs" in sent:
            assert sent["repairs"][0]["quote"] == "512"
            assert sent["repairs"][0]["evidence_ids"] == ["E3", "E4"]
            source_text = next(s["text"] for s in sent["sources"] if s["id"] == "E4")
            assert sent_quote in source_text and "5\n12" in source_text and "／" not in source_text
            value = {"repairs": [{"chapter_id": "C1", "block_index": 0, "quote": sent_quote}]}
        else:
            value = {"title": "滴定", "tags": [], "overview_paragraphs": ["实验内容。"]}
        return httpx.Response(200, json={"choices": [{"message": {"content": model_content(value)}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    async def run():
        async with model:
            result = await coordinator.run()
            assert await coordinator.run() == result
            return result
    result = asyncio.run(run())
    assert model.calls == len(requests) == 3 + repair_quote and evidence == before
    assert raw_quote in coordinator.original["E4"]["text"]
    block, issue = result["chapters"][0], result["source_issues"][0]
    assert block["evidence_ids"] == ["E1", "E2", "E3", "E4"] and issue["evidence_ids"] == ["E4"]
    assert block["time_ranges"] == [{"start_seconds": 0, "end_seconds": 10}] and block["timestamp_basis"] == "frame"
    assert "start_seconds" not in issue
    assert issue["quote"] == sent_quote
    saved = list(model.material_dir.glob("chapters-*.json"))
    assert len(saved) == 1 and json.loads(saved[0].read_text("utf-8")) == requests[1]
    assert "1-4mL" in notes_text("实验", 10, result) and "AgC1" in notes_markdown("实验", 10, result)
