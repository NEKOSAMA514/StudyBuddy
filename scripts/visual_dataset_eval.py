"""Frozen source-group StudyBuddy figure evaluation.

Requires a caller-provided private manifest (schema 1) and output directory.
Does not ship any personal data, asset IDs, or credentials. Run --check to
verify frozen inputs offline. --run uses the configured provider and stops on
its first 429. Figure candidates are never injected by this runner.
"""
from pathlib import Path
import argparse
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
import hashlib
import json
import logging
import sqlite3
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import Settings
from app.settings.model_store import settings_path, validate_stored
from app.settings.model_profiles import load_profiles, activate, task_model_config, execution_settings
from app.util.private_storage import read_private_json
from app.errors import AppError
from app.analysis.llm import request_context
from app.analysis.visual_pass import illustrate_note, _review_reading_value, lossless_position
from app.analysis.visual_direct import direct_packets
from app.analysis.visual_material import visual_jobs
from app.videos.model import ModelClient
from app.documents.model import DocumentModelClient


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def clear_figures(note):
    for key in ("chapters", "source_chapters"):
        for chapter in note.get(key, []):
            chapter.pop("visuals", None)


def load_case(db, data, case):
    kind = case["kind"]
    if kind == "video":
        source_id, fingerprint, raw = db.execute(
            "SELECT videos.id, fingerprint, result FROM tasks JOIN videos ON videos.id=tasks.video_id WHERE tasks.id=?",
            (case["task_id"],)).fetchone()
        records = [dict(row) for row in db.execute(
            "SELECT id,kind,start_seconds,end_seconds,text,image_name,confidence FROM evidence WHERE video_id=?",
            (source_id,))]
    elif kind == "document":
        source_id, fingerprint, raw = db.execute(
            "SELECT documents.id, fingerprint, result FROM document_tasks JOIN documents ON documents.id=document_tasks.document_id WHERE document_tasks.id=?",
            (case["task_id"],)).fetchone()
        records = json.loads((data / "documents" / source_id / "content.json").read_text(encoding="utf8"))["units"]
    else:
        raise ValueError("unsupported case kind")
    assert (source_id, fingerprint, digest(raw)) == (case["source_id"], case["source_fingerprint"], case["note_sha256"])
    note = json.loads(raw)
    assert note.get("complete")
    chapter = next(ch for ch in note.get("source_chapters", note["chapters"]) if ch["chapter_id"] == case["chapter_id"])
    assert digest(chapter["markdown"]) == case["chapter_sha256"]
    clear_figures(note)
    batch = scoped_jobs(case["chapter_id"])(note, records, kind)
    assert len(batch.jobs) == 1
    return note, records


def scoped_jobs(chapter_id):
    def jobs(note, records, kind):
        batch = visual_jobs(note, records, kind)
        # Keep the original note, all of its contextual prose and its arrangement.
        # Only limit which chapter receives the optional generation request.
        batch.jobs = [job for job in batch.jobs if job.chapter["chapter_id"] == chapter_id]
        return batch
    return jobs


def safe_retry_after(value):
    if not value:
        return None
    if value.isdigit():
        return int(value)
    try:
        return parsedate_to_datetime(value).isoformat()
    except (ValueError, TypeError, OverflowError):
        return None


def classify_error(body):
    # Store only a fixed label. Arbitrary provider text may contain private data.
    text = json.dumps(body, ensure_ascii=False).lower()
    if any(x in text for x in ("insufficient balance", "insufficient_quota", "quota_exceeded", "daily quota", "余额不足", "日限额", "quota exceeded")):
        return "balance_or_quota"
    if any(x in text for x in ("rate limit", "too many requests", "rate_limit", "频率", "每分钟")):
        return "rate_limit"
    return "unspecified"


# Separate a proposed *question* from a completed figure, even when the two
# calls intentionally share an operation name and run concurrently on one client.
_observed_phase = ContextVar("eval_visual_phase", default="drawing")


def persisted_modes(figures):
    """Split saved alternate presentations from appended diagrams, not just drafts."""
    in_place = sum((figure.get("presentation") or {}).get("mode") == "replace" for figure in figures)
    return {"in_place": in_place, "appended": len(figures) - in_place}


def figure_outcome(events, responses, validations, reviews, persisted):
    if persisted:
        return "figures"
    if events and events[-1]["http"] >= 400:
        return "provider_failed"
    proposed = [r for r in responses if r.get("phase") == "discovery"]
    drawn = [r for r in responses if r.get("operation") == "visuals" and r.get("phase") != "discovery"]
    if any(v["approved"] for v in reviews):
        return "placement_rejected"
    if any(v["submitted"] for v in reviews):
        if any(v.get("review_validated") for v in validations):
            return "review_rejected"
        return "review_unverified"
    if any((r.get("candidate_count") or 0) > 0 for r in drawn) or any(r.get("early_candidates") for r in proposed):
        return "schema_or_evidence_rejected"
    if drawn and all(r.get("candidate_count") == 0 for r in drawn):
        return "empty_candidate"
    if proposed and all(r.get("candidate_count") == 0 for r in proposed):
        return "no_opportunity_selected"
    return "no_validated_response"


def observer(base):
    class Observed(base):
        def __init__(self, settings):
            super().__init__(settings)
            self.events, self.validations, self.responses, self.review_counts = [], [], [], []

        @asynccontextmanager
        async def response(self, client, payload):
            async with super().response(client, payload) as resp:
                ev = {"operation": request_context.get()[0], "phase": _observed_phase.get(), "http": resp.status_code,
                      "sent_model": payload["model"], "returned_models": []}
                self.events.append(ev)
                if resp.status_code == 429:
                    try:
                        await resp.aread()
                        body = resp.json()
                    except Exception:
                        body = {}
                    ev["reason"] = classify_error(body)
                    ev["retry_after"] = safe_retry_after(resp.headers.get("Retry-After"))
                    # Evaluation stops immediately instead of product's generic retry.
                    # This only handles transport failure, not the generation rules.
                    raise AppError("model_rate_limited", "evaluation stopped after 429")
                if self.settings.llm_stream:
                    lines = resp.aiter_lines
                    async def inspect_lines():
                        async for line in lines():
                            if line.startswith("data:") and line[5:].lstrip().startswith("{"):
                                try:
                                    val = json.loads(line[5:])
                                except ValueError:
                                    val = {}
                                if val.get("model") and val["model"] not in ev["returned_models"]:
                                    ev["returned_models"].append(val["model"])
                                if val.get("usage"):
                                    ev["usage"] = {k: v for k, v in val["usage"].items()
                                                   if k in ("prompt_tokens", "completion_tokens", "total_tokens")}
                            yield line
                    resp.aiter_lines = inspect_lines
                elif resp.status_code < 400:
                    await resp.aread()
                    try:
                        val = resp.json()
                        if val.get("model"):
                            ev["returned_models"].append(val["model"])
                    except ValueError:
                        pass
                yield resp

        async def request(self, messages, *args, **kw):
            value = await super().request(messages, *args, **kw)
            assert self.settings.llm_key not in value
            event = {"operation":request_context.get()[0], "phase":_observed_phase.get(), "raw":value}
            if event["operation"] == "visuals":
                try:
                    candidate_raw = json.loads(self.unwrap(value)).get("visuals")
                    event["candidate_count"] = len(candidate_raw) if isinstance(candidate_raw, list) else None
                    if event["phase"] == "discovery" and isinstance(candidate_raw, list):
                        event["proposal_count"] = sum(isinstance(item, dict) and set(item) in (
                            {"kind", "question", "anchor_ref"}, {"kind", "question", "anchor"}
                        ) for item in candidate_raw)
                        event["early_candidates"] = len(candidate_raw) - event["proposal_count"]
                except (ValueError, AttributeError):
                    event["candidate_count"] = None
            self.responses.append(event)
            return value

        async def generate(self, operation, payload, validate):
            def observe_validate(value):
                event = {"operation": operation, "phase": _observed_phase.get()}
                self.validations.append(event)
                if isinstance(value, dict) and operation == "visuals":
                    raw = value.get("visuals")
                    event["candidate_count"] = len(raw) if isinstance(raw, list) else None
                try:
                    accepted = validate(value)
                except Exception as exc:
                    event["validation_error"] = type(exc).__name__
                    raise
                if operation == "visuals" and isinstance(accepted, dict):
                    event["legal_count"] = len(accepted.get("visuals", []))
                elif operation == "visuals_verify":
                    event["review_validated"] = True
                return accepted
            phase = ("discovery" if operation == "visuals" and payload.get("visual_plan") == "discover"
                     else "review" if operation == "visuals_verify" else "drawing")
            token = _observed_phase.set(phase)
            try:
                return await super().generate(operation, payload, observe_validate)
            finally:
                _observed_phase.reset(token)
    return Observed


def dump(path, val):
    path.write_text(json.dumps(val, ensure_ascii=False, indent=2), encoding="utf8")


def configured_settings(args, manifest):
    settings = Settings(data_dir=args.data)
    settings = load_profiles(settings, validate_stored(read_private_json(settings_path(settings))))
    expected = manifest["settings"]
    assert (settings.llm_provider, settings.llm_model, settings.llm_stream, settings.llm_json_mode,
            settings.llm_input_text_limit, settings.llm_output_tokens, digest(settings.summary_prompt)) == (
        expected["provider"], expected["model"], expected["stream"], expected["json_mode"],
        expected["input_limit"], expected["output_tokens"], expected["summary_prompt_sha256"])
    # Record and compare all execution settings, not token/profile identity.
    config=task_model_config(settings)
    full={k:v for k,v in config.items() if k!="llm_profile_id"}
    sidecar=args.manifest.with_name("execution-parameters.json")
    if args.write_execution_parameters:
        if sidecar.exists():
            raise ValueError("execution parameters already recorded")
        dump(sidecar,{"manifest_sha256":hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
                      "captured_at":datetime.now(timezone.utc).isoformat(),
                      "notice":"Post-run snapshot of active parameters, used to lock subsequent account-only rerun.",
                      "execution_sha256":canonical_hash(full)})
    if sidecar.exists():
        recorded=json.loads(sidecar.read_text(encoding="utf8"))
        assert recorded["manifest_sha256"] == hashlib.sha256(args.manifest.read_bytes()).hexdigest()
        assert recorded["execution_sha256"] == canonical_hash(full), "active frozen execution parameters drifted"
    elif args.profile:
        raise ValueError("record active execution parameters before selecting a profile")
    if args.profile:
        selected=activate(settings,args.profile)
        assert (selected.llm_provider,selected.llm_model,selected.llm_base_url) == (
            settings.llm_provider,settings.llm_model,settings.llm_base_url)
        settings=execution_settings(settings,{**config,"llm_profile_id":args.profile})
        assert canonical_hash({k:v for k,v in task_model_config(settings).items() if k!="llm_profile_id"}) == canonical_hash(full)
    return settings


def canonical_hash(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def input_hashes(args, manifest, cases, db):
    settings=configured_settings(args, manifest)
    values=[]
    for split,case in cases:
        note,records=load_case(db,args.data,case)
        job=scoped_jobs(case["chapter_id"])(note,records,case["kind"]).jobs[0]
        model=(ModelClient if case["kind"]=="video" else DocumentModelClient)(settings)
        payload = None if lossless_position(job) else next((p for _, p in direct_packets([job], model)), None)
        values.append({"split":split,"task_id":case["task_id"],"chapter_id":case["chapter_id"],
                       "markdown_sha256":digest(job.markdown),"sources_sha256":canonical_hash(job.sources),
                       "note_passages_sha256":canonical_hash(job.note_passages),
                       "request_payload_sha256":canonical_hash(payload),
                       "sources_count":len(job.sources),"has_request_payload":payload is not None})
    return values


async def run(args, manifest, cases, db):
    settings=configured_settings(args, manifest)
    assert settings.llm_key
    if args.out.exists() and any(args.out.iterdir()):
        raise ValueError("output directory must be new or empty; preserve previous evidence")
    args.out.mkdir(parents=True, exist_ok=True)
    summary = []
    halted = False
    for index, (split, case) in enumerate(cases):
        label = f"{index:02}-{split}-{case['group']}-{case['chapter_id']}"
        row = {"split": split, "group": case["group"], "chapter_id": case["chapter_id"],
               "profile_id":settings.llm_profile_id,
               "title":case["title"], "rendered_count":None}
        if "保守" in case["historical_scope"]:
            row["status"] = "held_as_leakage_guard_not_scored"
        elif halted:
            row["status"] = "not_tested_provider_stopped"
        else:
            note, records = load_case(db, args.data, case)
            model = observer(ModelClient if case["kind"] == "video" else DocumentModelClient)(settings)
            timings = {}
            async with model:
                async def observe_review(figures, job, active_model, rejected=None, **kwargs):
                    approved = await _review_reading_value(figures, job, active_model, rejected, **kwargs)
                    model.review_counts.append({"submitted":len(figures), "approved":len(approved),
                                                "figures":figures})
                    return approved
                with patch("app.analysis.visual_material.visual_jobs", scoped_jobs(case["chapter_id"])), \
                     patch("app.analysis.visual_pass._review_reading_value", observe_review):
                    result = await illustrate_note(note, records, case["kind"], model, timings)
            assert all(a["markdown"] == b["markdown"] for a,b in zip(note["chapters"], result["chapters"]))
            source_chapters = result.get("source_chapters", result["chapters"])
            target = next(ch for ch in source_chapters if ch["chapter_id"] == case["chapter_id"])
            figures = target.get("visuals", [])
            halted = any(e["http"] == 429 for e in model.events)
            vc = [v for v in model.validations if v["operation"] == "visuals" and v["phase"] != "discovery"]
            generated_responses = [r for r in model.responses if r["operation"] == "visuals" and r["phase"] != "discovery"]
            plans = [r for r in model.responses if r["phase"] == "discovery"]
            early_legal = sum(v.get("legal_count", 0) for v in model.validations if v["phase"] == "discovery")
            early_count = sum(r.get("early_candidates", 0) for r in plans)
            row.update(requests=model.events, timings=timings,
                       discovery_requests=len(plans),
                       proposed_opportunities=sum(r.get("proposal_count", 0) for r in plans),
                       candidates=early_count+sum(v.get("candidate_count") or 0 for v in generated_responses),
                       schema_candidates=sum(v.get("candidate_count") or 0 for v in vc),
                       legal=sum(v["submitted"] for v in model.review_counts),
                       local_lossless=sum(1 for f in figures if not model.events and f.get("presentation", {}).get("mode") == "replace"),
                       submitted_to_review=sum(v["submitted"] for v in model.review_counts),
                       independent_review_passed=sum(v["approved"] for v in model.review_counts),
                       persisted=len(figures), persisted_modes=persisted_modes(figures),
                       status=figure_outcome(model.events, model.responses, model.validations, model.review_counts, len(figures)),
                       output_file=f"{label}.json", raw_generation_responses=len(generated_responses))
            dump(args.out / row["output_file"], {"task_id":case["task_id"],"source_id":case["source_id"],
                "note":result, "events":model.events, "validations":model.validations,
                "review_counts":model.review_counts,"responses":model.responses})
        summary.append(row)
        dump(args.out / "summary.json", summary)
        print(json.dumps(row, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--profile", help="existing configured profile ID; selection is in-memory only")
    parser.add_argument("--split",choices=["验证集","测试集","all"],default="all")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="check frozen inputs offline (default)")
    mode.add_argument("--run",action="store_true",help="make actual provider requests")
    mode.add_argument("--write-execution-parameters",action="store_true",
                      help="record private hash of current full execution settings (no network)")
    mode.add_argument("--write-input-hashes",action="store_true",
                      help="create one private sidecar of current source/job/payload hashes (no network)")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf8"))
    assert manifest["schema"] == 1
    current = subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    # Permit a later tooling-only commit, but never a change to the actual
    # generation/model/reading rules used by the frozen split.
    if subprocess.run(["git","-C",str(ROOT),"diff","--quiet",manifest["revision"],"--","backend/app","frontend/src"]).returncode:
        raise ValueError("frozen product rules differ from checkout")
    if subprocess.check_output(["git","-C",str(ROOT),"ls-files","--others","--exclude-standard","--",
                                "backend/app","frontend/src"],text=True).strip():
        raise ValueError("untracked product rule files in checkout")
    a,b = (manifest["sets"][k] for k in ("测试集","验证集"))
    assert not {x["source_fingerprint"] for x in a} & {x["source_fingerprint"] for x in b}
    assert not {x["group"] for x in a} & {x["group"] for x in b}
    cases = [(k,c) for k in ("验证集","测试集") for c in manifest["sets"][k]]
    db=sqlite3.connect((args.data/"studybuddy.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    for split,case in cases:
        load_case(db,args.data,case)
    guards=sum("保守" in x["historical_scope"] for x in a)
    print("verified frozen inputs; scored test:",len(a)-guards,"leakage guards:",guards,
          "validation:",len(b),"rules:",manifest["revision"],"checkout:",current,flush=True)
    sidecar=args.manifest.with_name("input-hashes.json")
    frozen_file_sha256=hashlib.sha256(args.manifest.read_bytes()).hexdigest()
    if args.write_execution_parameters:
        configured_settings(args,manifest)
        print("recorded private execution parameter hash",flush=True)
    elif args.write_input_hashes:
        if sidecar.exists():
            raise ValueError("input hash sidecar already exists; never overwrite it")
        dump(sidecar,{"manifest_sha256":frozen_file_sha256,"rules":manifest["revision"],
                      "captured_at":datetime.now(timezone.utc).isoformat(),
                      "notice":"Prepared input hashes at capture time; this does not assert that every item was transmitted.",
                      "inputs":input_hashes(args,manifest,cases,db)})
        print("wrote private input hash sidecar",flush=True)
    elif sidecar.exists():
        recorded=json.loads(sidecar.read_text(encoding="utf8"))
        assert (recorded["manifest_sha256"],recorded["rules"]) == (frozen_file_sha256,manifest["revision"])
        assert recorded["inputs"] == input_hashes(args,manifest,cases,db), "frozen source/job/request payload changed"
        print("verified private source/job/request payload hashes",flush=True)
    elif args.run:
        raise ValueError("create a private input hash sidecar before online evaluation")
    if args.run:
        assert args.out is not None
        logging.disable(logging.CRITICAL)
        selected_cases=[x for x in cases if args.split=="all" or x[0]==args.split]
        asyncio.run(run(args,manifest,selected_cases,db))


if __name__ == "__main__":
    main()
