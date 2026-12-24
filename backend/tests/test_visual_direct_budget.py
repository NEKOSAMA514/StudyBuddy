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


def test_long_note_sends_every_chapter_in_order_once_with_no_middle_loss():
    # Each fits the user's setting, but neither the old 10k threshold nor
    # the two-packet shortcut. No part of a chapter appears twice on wire.
    jobs = [make_job(i, str(i)*12000) for i in range(9)]
    packets = list(direct_packets(jobs, Meter()))
    assert len(packets) == 5
    rows = [r for _, p in packets for r in [p, *p.get("other_chapters", ())]]
    assert [(r["chapter_id"], r["finished_markdown"]) for r in rows] == [
        (j.chapter["chapter_id"], j.markdown) for j in jobs]
    assert all(Meter().input_characters("visuals",p)<=Meter.settings.llm_input_text_limit for _,p in packets)


def test_oversize_chapter_split_without_overlapping_or_cutting_other_chapters():
    meter = Meter()
    meter.settings = SimpleNamespace(llm_input_text_limit=3200)
    jobs = [make_job(1,"a"*4200+"\n"+"b"*4400), make_job(2, "Another readable chapter.")]
    packets = list(direct_packets(jobs, meter))
    rows = [r for _, p in packets for r in [p, *p.get("other_chapters", ())]]
    assert "".join(r["finished_markdown"] for r in rows if r["chapter_id"]=="C1") == jobs[0].markdown
    assert rows[-1]["chapter_id"]=="C2" and rows[-1]["finished_markdown"]==jobs[-1].markdown
    assert all(meter.input_characters("visuals",p)<=3200 for _,p in packets)


@pytest.mark.parametrize("bad,output", [("rate",700), ("truncated",6400), ("invalid",16384)])
def test_invalid_or_rate_limited_drawing_never_resends_or_loses_prose(monkeypatch,bad,output):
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
        async with ModelClient(Settings(llm_key="fake",llm_stream=False,llm_output_tokens={**Settings().llm_output_tokens,"overview":output},llm_model="deepseek-ai/DeepSeek-V4.1-Flash-1017")) as m:
            return await illustrate_note(n,[],"document",m,{})
    assert asyncio.run(go())==n
    assert len(sent)==1 and sent[0]["max_tokens"]==output
    assert "thinking" not in sent[0] and "enable_thinking" not in sent[0]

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

def test_multiple_valid_drawings_in_one_response_survive_invalid_first_and_later_batches():
    from app.analysis.schemas import VisualSuggestions
    svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 50'><circle cx='20' cy='20' r='8'/></svg>"
    texts = [f"At station {n}, the river turns to the east." for n in range(4)]
    def drawing(cid, quote):
        return {"kind": "drawing", "chapter_id": cid, "question": "Which way?",
                "evidence": quote, "svg": svg}
    class Model(Meter):
        settings = SimpleNamespace(llm_input_text_limit=1600)
        calls = []
        def check_stop(self): pass
        async def generate(self, op, payload, validate):
            rows = [payload, *payload.get("other_chapters", ())]
            self.calls.append([r["finished_markdown"] for r in rows])
            figures = [drawing("C0", "Missing quotation.")]
            if texts[0] in rows[0]["finished_markdown"]:
                figures.append({**drawing("C0", texts[0]), "anchor": texts[-1]})
            for r in rows:
                figures.extend(drawing(r["chapter_id"], t) for t in texts if t in r["finished_markdown"])
            return validate(VisualSuggestions(visuals=figures).model_dump())
    paragraphs = [texts[0], texts[1], texts[2], "filler "*100, texts[3]]
    note = {"complete": True, "chapters": [{"chapter_id": "C0", "markdown": "\n\n".join(paragraphs)}]}
    m = Model()
    res = asyncio.run(illustrate_note(note, [], "document", m, {}))
    assert len(m.calls) > 1
    assert "".join(t for group in m.calls for t in group) == note["chapters"][0]["markdown"]
    assert [f["anchor"] for f in res["chapters"][0]["visuals"]] == texts

@pytest.mark.parametrize("kind,endpoint", [
    ("document", "https://api-inference.modelscope.cn/v1"),
    ("video", "https://api.deepseek.com/v1"),
    ("video", "https://api.deepseek.com"),
])
def test_drawing_inherits_deepseek_mode_instead_of_selecting_it(monkeypatch, kind, endpoint):
    from app.documents.model import DocumentModelClient
    quote = "The downstream branch joins the upstream branch at the gate."
    svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 80 40'><path d='M 5 5 L 40 20 L 75 20 M 5 35 L 40 20' stroke='#145678' fill='none'/></svg>"
    reply = {"visuals": [{"kind": "drawing", "chapter_id": "C1", "question": "Where do the two paths join?",
                          "evidence": quote, "svg": svg}]}
    sent = []
    async def respond(req):
        body = json.loads(req.content)
        sent.append(body)
        assert not ({"thinking", "enable_thinking", "reasoning_effort"} & body.keys())
        # Synthetic transport metadata and final content are separate. The image must
        # be the supplied final SVG, never an inferred picture or private trace.
        data = {"choices": [{"delta": {"content": json.dumps(reply)}, "finish_reason": "stop"}]}
        wire = "data: " + json.dumps(data) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, text=wire)
    original=httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:original(transport=httpx.MockTransport(respond),**kw))
    async def run():
        settings = Settings(llm_key="fake", llm_stream=True, llm_base_url=endpoint,
                            llm_model="deepseek-ai/DeepSeek-V4.1-Flash-1017")
        async with (DocumentModelClient if kind=="document" else ModelClient)(settings) as model:
            return await illustrate_note({"complete":True,"chapters":[{"chapter_id":"C1","markdown":quote,"evidence_ids":[]}]},
                                         [], kind, model, {})
    result = asyncio.run(run())
    assert len(sent)==1 and result["chapters"][0]["visuals"][0]["svg"]==svg
