"""Budget and chapter boundaries of direct, optional illustrations."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.analysis.visual_direct import direct_packets
from app.analysis.visual_material import VisualJob
from app.analysis.visual_pass import illustrate_note
from app.config import Settings
from app.videos.model import ModelClient


def make_job(n, text):
    return VisualJob({"chapter_id":f"C{n}", "markdown":text}, text, ())


class Meter:
    settings = SimpleNamespace(llm_input_text_limit=30000)
    def input_characters(self, op, payload):
        return 1000 + len(json.dumps(payload))


def test_packets_cover_every_short_chapter_exactly_once_and_do_not_resend_transcripts():
    jobs=[make_job(i, "whole finished text "*12 + str(i)) for i in range(9)]
    packets=list(direct_packets(jobs,Meter()))
    assert len(packets)==1
    group, p = packets[0]
    assert group==jobs and p["sources"]==[]
    assert [c["finished_markdown"] for c in [p,*p["other_chapters"]]] == [j.markdown for j in jobs]


def test_wire_message_lists_complete_chapters_as_peers_without_duplicate_anchors():
    from app.analysis.visual_pass import visual_messages
    jobs = [make_job(1, "A complete first chapter."), make_job(2, "A different entire chapter.")]
    _, packet = next(direct_packets(jobs, Meter()))
    messages = visual_messages(packet, preference="concise")
    data = json.loads(messages[-1]["content"])
    assert list(data["finished_markdown"].items()) == [
        (job.chapter["chapter_id"], job.markdown) for job in jobs]
    assert set(data) == {"visual_plan", "finished_markdown", "task"}
    assert list(data)[-1] == "task" and data["task"]
    assert any("concise" in m["content"] for m in messages[:-1])


def test_oversize_never_sent_and_long_notes_have_a_hard_packet_limit():
    jobs=[make_job(i, str(i)*5000) for i in range(9)]
    jobs.insert(0,make_job(10,"x"*20000))
    packets=list(direct_packets(jobs,Meter()))
    assert [p["chapter_id"] for _,p in packets]==["C0","C8"]
    assert all(Meter().input_characters("visuals",p)<=10000 for _,p in packets)


@pytest.mark.parametrize("bad", ["rate", "truncated", "invalid"])
def test_invalid_or_rate_limited_drawing_never_resends_or_loses_prose(monkeypatch,bad):
    sent=[]
    async def respond(request):
        body=json.loads(request.content);sent.append(body)
        if bad=="rate":
            return httpx.Response(429,json={"error":{"message":"Rate limit"}})
        end="length" if bad=="truncated" else "stop"
        return httpx.Response(200,json={"choices":[{"finish_reason":end,"message":{"content":"invalid"}}]})
    original=httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:original(transport=httpx.MockTransport(respond),**kw))
    n={"complete":True,"chapters":[{"chapter_id":f"C{i}","markdown":f"Chapter {i} is unchanged and unique."} for i in range(9)]}
    async def go():
        async with ModelClient(Settings(llm_key="fake",llm_stream=False,llm_model="deepseek-ai/DeepSeek-V4.1-Flash-1017")) as m:
            return await illustrate_note(n,[],"document",m,{})
    assert asyncio.run(go())==n
    assert len(sent)==1 and sent[0]["max_tokens"]<=1500
    assert sent[0]["thinking"]=={"type":"disabled"}

@pytest.mark.parametrize("reply", ["drawing", "missing", "foreign_chapter", "wrong_quote", "old_layout"])
def test_packet_saves_only_authored_svg_with_its_actual_chapter(reply):
    first, second = "The first chapter introduces a separate topic.", "Two branches meet again at the river mouth."
    svg = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 240 120'>"
           "<path d='M 20 10 L 110 65 L 220 65 M 20 110 L 110 65' fill='none' stroke='#207465'/></svg>")
    raw = {"kind":"drawing", "chapter_id":"C2", "question":"Where do the branches meet?",
           "evidence":second, "svg":svg}
    if reply == "missing": raw.pop("svg")
    if reply == "foreign_chapter": raw["chapter_id"] = "C99"
    if reply == "wrong_quote": raw["evidence"] = first
    if reply == "old_layout": raw = {"kind":"flow", "chapter_id":"C2", "anchor":second, "stages":["one","two","three"]}
    class Model(Meter):
        calls = []
        def check_stop(self): pass
        async def generate(self, op, payload, validate):
            self.calls.append(op)
            assert "other_chapters" in payload and payload["other_chapters"][0]["finished_markdown"] == second
            return validate({"visuals":[raw]})
    model = Model()
    note = {"complete":True,"chapters":[{"chapter_id":"C1", "markdown":first},{"chapter_id":"C2","markdown":second}]}
    result = asyncio.run(illustrate_note(note, [], "document", model, {}))
    assert model.calls == ["visuals"] and "visuals" not in note["chapters"][1]
    assert result["chapters"][0] == note["chapters"][0]
    if reply != "drawing":
        assert result == note
    else:
        figure, = result["chapters"][1]["visuals"]
        assert figure["svg"].encode() == raw["svg"].encode()
        assert figure["anchor"] == figure["evidence"] == second and figure["evidence_source"] == "note"
