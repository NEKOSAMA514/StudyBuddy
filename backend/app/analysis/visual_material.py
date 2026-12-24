"""Adapt completed notes to optional, source-grounded figure jobs."""
from copy import deepcopy
from dataclasses import dataclass
from collections.abc import Mapping

from .inline_visuals import checked_visuals, note_evidence_passages


def note_metadata_passages(note):
    """Reader-visible titles and final detailed overview (not outline previews)."""
    values = [note.get("title"), *(chapter.get("title") for chapter in note.get("chapters", ()))]
    if note.get("note_style") != "concise":
        values.extend(note.get("overview_paragraphs", ()))
    return tuple(value for value in values if isinstance(value, str) and value.strip()
                 and "<!--" not in value and "-->" not in value)


@dataclass
class VisualJob:
    chapter: dict
    markdown: str
    sources: tuple[str, ...]
    sections: tuple[str, ...] = ()
    note_passages: tuple[str, ...] | None = None

    def __post_init__(self):
        if self.note_passages is None:
            self.note_passages = note_evidence_passages(self.markdown)


def _sources(chapter, records, kind):
    spans, key, ids = (("source_spans", "unit_id", "source_ids") if kind == "document"
                       else ("evidence_spans", "evidence_id", "evidence_ids"))
    if spans in chapter:
        for span in chapter[spans]:
            source = records.get(span[key])
            start, end = span["start_offset"], span["end_offset"]
            if source and 0 <= start < end <= len(source["text"]):
                yield source["text"][start:end]
    else:
        for identifier in chapter.get(ids, ()):
            if identifier in records:
                yield records[identifier].get("text", "")


def _speech_positions(records):
    ordered = sorted((r for r in records.values() if r["kind"] == "speech" and r.get("text", "").strip()),
                     key=lambda r: (r["start_seconds"], r["end_seconds"], r["id"]))
    return {r["id"]: i for i, r in enumerate(ordered)}


def _speech_groups(chapter, records, speech_positions, full_ids):
    """Only join truly consecutive speech within an existing material group."""
    from ..videos.model_input import pack_chapter_material

    items = [records[i] for i in chapter["evidence_ids"] if i in records and records[i].get("text", "").strip()]
    if sum(r["kind"] == "speech" and r["id"] in full_ids for r in items) < 2:
        return
    items.sort(key=lambda r: (r["start_seconds"], r["end_seconds"], r["id"]))
    _, _, groups = pack_chapter_material({"primary": items, "time_ranges": chapter.get("time_ranges", [])})
    for group in groups.values():
        run = []
        for item in (r for r in group if r["kind"] == "speech"):
            if item["id"] not in full_ids or (run and speech_positions[item["id"]] != speech_positions[run[-1]["id"]] + 1):
                if len(run) > 1:
                    yield "\n".join(r["text"].strip() for r in run)
                run = []
            if item["id"] in full_ids:
                run.append(item)
        if len(run) > 1:
            yield "\n".join(r["text"].strip() for r in run)


def video_visual_sources(chapter, records, *, allow_legacy_join=False, speech_positions=None):
    """Exact chapter slices plus complete, adjacent speech cues in one material group.

    Concise spans may split an original cue across chapters; those cue slices are
    individually valid but can never be joined with another cue. A missing cue is
    also a hard break, even if the adjacent owned cues have overlapping times.
    """
    sources = list(_sources(chapter, records, "video"))
    if "evidence_spans" in chapter:
        full_ids = {span["evidence_id"] for span in chapter["evidence_spans"]
                    if span["evidence_id"] in records and span["start_offset"] == 0
                    and span["end_offset"] == len(records[span["evidence_id"]]["text"])}
    elif allow_legacy_join:
        full_ids = set(chapter["evidence_ids"]).intersection(records)
    else:
        full_ids = set()
    if len(full_ids) > 1:
        positions = _speech_positions(records) if speech_positions is None else speech_positions
        sources.extend(_speech_groups(chapter, records, positions, full_ids))
    return tuple(dict.fromkeys(sources))


class VisualBatch:
    def __init__(self, note, records, kind):
        self._note = deepcopy(note)
        self._records = records if isinstance(records, Mapping) else {r["id"]: r for r in records}
        self._arranged = kind == "video" and "source_chapters" in note
        self._legacy = note.get("arrangement_version", 1) == 1
        self.jobs = []
        chapters = self._note["source_chapters"] if self._arranged else self._note["chapters"]
        sections = {}
        if self._arranged:
            from ..videos.concise_arrangement import section_catalog

            catalog = section_catalog(chapters, self._records, legacy=self._legacy, arrangement=self._note["arrangement"])
            omitted = set(note["arrangement"].get("omitted", ()))
            for key, (_, markdown, chapter, _) in catalog.items():
                if key not in omitted:
                    sections.setdefault(chapter["chapter_id"], []).append(markdown)
        detailed_video = kind == "video" and not self._arranged and note.get("note_style") != "concise"
        speech_positions = _speech_positions(self._records) if kind == "video" else None
        note_passages = tuple(dict.fromkeys((*note_metadata_passages(self._note),
            *(p for chapter in self._note["chapters"] for p in note_evidence_passages(chapter["markdown"])))))

        for chapter in chapters:
            retained = tuple(sections.get(chapter["chapter_id"], ()))
            if self._arranged and not retained:
                continue
            markdown = "\n\n".join(retained) if self._arranged else chapter["markdown"]
            source_texts = (video_visual_sources(chapter, self._records, allow_legacy_join=detailed_video,
                                                speech_positions=speech_positions) if kind == "video"
                            else tuple(_sources(chapter, self._records, kind)))
            if markdown.strip() and (source_texts or note_evidence_passages(markdown)):
                self.jobs.append(VisualJob(chapter, markdown, tuple(dict.fromkeys(source_texts)), retained, note_passages))

    def apply(self, job, raw_visuals):
        if not any(job is existing for existing in self.jobs):
            raise ValueError("visual_job_does_not_belong_to_batch")
        visuals = checked_visuals(raw_visuals, job.markdown, job.sources, note_passages=job.note_passages)
        # A joined view can create a synthetic anchor or hide ambiguity in source
        # text. Enforce the original chapter and an individually retained section.
        visuals = [v for v in visuals if job.chapter["markdown"].count(v["anchor"]) == 1
                   and (not self._arranged or any(v["anchor"] in section for section in job.sections))]
        if visuals:
            job.chapter["visuals"] = visuals
        else:
            job.chapter.pop("visuals", None)

    def finish(self):
        if self._arranged:
            from ..videos.concise_arrangement import assemble, section_catalog

            catalog = section_catalog(self._note["source_chapters"], self._records, legacy=self._legacy,
                                      arrangement=self._note["arrangement"])
            _, self._note["chapters"] = assemble(self._note["arrangement"], catalog, legacy=self._legacy)
        return deepcopy(self._note)


def visual_jobs(note, records, kind):
    """Return a private batch; optional figures never mutate the input note."""
    if kind not in ("document", "video"):
        raise ValueError("unsupported_visual_material_kind")
    return VisualBatch(note, records, kind)
