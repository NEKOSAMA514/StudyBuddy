"""共用模型输出契约，不包含特定来源的位置字段。"""
from typing import Annotated, Any, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer
from .content_types import CONTENT_TYPES, complete_content_type


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VisualDraft(Record):
    # Optional model suggestions never make the text response invalid. They are
    # grounded against the actual chapter markdown and original text at assembly.
    visuals: Any = None

    @model_serializer(mode="wrap")
    def omit_missing_visuals(self, handler):
        value = handler(self)
        if value.get("visuals") is None:
            value.pop("visuals", None)
        return value


class VisualSuggestions(Record):
    visuals: list[Any] = Field(max_length=2)


class VisualReview(Record):
    id: str = Field(min_length=4, max_length=8, strict=True)
    supported: bool = Field(strict=True)


ReadingAction = Literal["read", "locate", "align", "simulate", "calculate", "trace", "select_view", "unknown"]


class ReadingComparison(Record):
    prose_actions: list[ReadingAction] = Field(min_length=1, max_length=7)
    prose_quotes: list[Annotated[str, Field(min_length=6, max_length=300, strict=True)]] | None = Field(default=None, min_length=1, max_length=4)
    prose_refs: list[Annotated[str, Field(pattern=r"^P[1-9]\d*$", strict=True)]] | None = Field(default=None, min_length=1, max_length=4)
    prose_task: str = Field(min_length=1, max_length=180, strict=True)
    diagram_actions: list[ReadingAction] = Field(min_length=1, max_length=7)
    diagram_marks: list[Annotated[str, Field(min_length=1, max_length=96, strict=True)]] | None = Field(default=None, max_length=8)
    diagram_refs: list[Annotated[str, Field(pattern=r"^M[1-9]\d*$", strict=True)]] | None = Field(default=None, max_length=8)
    encoding: Literal["position", "connection", "state", "scale", "shape", "phase", "text_only", "unknown"]
    diagram_task: str = Field(min_length=1, max_length=180, strict=True)
    complete: bool = Field(strict=True)
    extra_effort: bool = Field(strict=True)
    misleading: bool = Field(strict=True)
    replacement_covers: bool | None = Field(default=None, strict=True)


class EditorialDecision(Record):
    id: str = Field(min_length=2, max_length=3, strict=True)
    plain_answer: str = Field(min_length=1, max_length=240, strict=True)
    # Old diagnostic/replay files can still be parsed; only a complete new
    # comparison can authorize a fresh figure in the product.
    verdict: Literal["text_clearer", "unclear", "diagram_clearer"] | None = None
    comparison: ReadingComparison | None = None


class VisualReviews(Record):
    # Parse the envelope only. Each figure's independently required facts and
    # editorial decision are validated together before that figure can persist.
    reviews: list[Any] = Field(max_length=24)
    editorial: list[Any] = Field(min_length=1, max_length=2)


class ConciseNote(VisualDraft):
    content_type: str = Field(json_schema_extra={"enum": list(CONTENT_TYPES)})
    title: str = Field(min_length=1)
    markdown: str = Field(min_length=1)

    @field_validator("content_type")
    @classmethod
    def normalize_type(cls, value):
        return complete_content_type(value)


class ChapterPlan(Record):
    title: str = Field(min_length=1)
    core_question: str = Field(min_length=1)
    topics: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)
    start_anchor_id: str = Field(min_length=1)


class Fact(Record):
    text: str = Field(min_length=1)


class SourceIssue(Record):
    kind: Literal["source_issue"]
    quote: str | None = None
    reason: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    critical: bool = True


class Extracted(Record):
    facts: list[Fact]
    issues: list[dict] = Field(default_factory=list)


class ChapterDraft(VisualDraft):
    chapter_id: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    markdown: str = Field(min_length=1)
    issues: list[dict] = Field(default_factory=list)


class ChapterBatch(Record):
    chapters: list[ChapterDraft] = Field(min_length=1)


class QuoteRepair(Record):
    chapter_id: str = Field(min_length=1)
    block_index: int = Field(ge=0)
    quote: str = Field(min_length=1)


class QuoteRepairs(Record):
    repairs: list[QuoteRepair] = Field(min_length=1)


class Overview(Record):
    title: str = Field(min_length=1)
    tags: list[Annotated[str, Field(min_length=1)]]
    overview_paragraphs: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)
