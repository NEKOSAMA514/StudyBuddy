import hashlib
import json
from .prompts import CHAPTER_MODE_INSTRUCTIONS, CHAPTER_RANGE_INSTRUCTION, SYSTEM_SUMMARY_PROMPT, VIDEO_INSTRUCTIONS, VIDEO_STYLES
from .schemas import FORMAT_VERSION, LEGACY_FORMAT_VERSION, SCHEMAS
from .segments import generation_flow
from ..analysis.inline_visuals import VISUAL_GUIDANCE
from ..analysis.visual_pass import (VALUE_GUIDANCE, INTERPRETATION_GUIDANCE, INTERPRETATION_REVIEW_GUIDANCE,
                                   SELECTION_GUIDANCE, CORRECTION_GUIDANCE)
from ..analysis.budgets import NOTE_OUTPUT_TOKENS
from ..analysis.content_types import CONTENT_TYPES
from ..errors import AppError


# 视频身份保留原 JSON 序列化和前 16 位摘要，与文档完整哈希分别维护。
def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


# 版本由实际提示词、预算和输出结构计算，纯说明注释不改变任务兼容身份。
PROMPT_VERSION = "video-notes-v17-chapter-modes-" + digest([
    SYSTEM_SUMMARY_PROMPT, VIDEO_STYLES, CHAPTER_RANGE_INSTRUCTION, CHAPTER_MODE_INSTRUCTIONS, NOTE_OUTPUT_TOKENS, VISUAL_GUIDANCE, VALUE_GUIDANCE,
    INTERPRETATION_GUIDANCE, INTERPRETATION_REVIEW_GUIDANCE, SELECTION_GUIDANCE, CORRECTION_GUIDANCE,
    {key: instruction for key, instruction in VIDEO_INSTRUCTIONS.items() if key not in {"concise", "concise_arrange"}},
    {key: schema.model_json_schema() for key, schema in SCHEMAS.items() if key not in {"concise", "concise_arrange"}}])

CONCISE_PROMPT_VERSION = "video-concise-arranged-" + digest([
    "verified-section-anchors-v1", VISUAL_GUIDANCE, VALUE_GUIDANCE, INTERPRETATION_GUIDANCE, INTERPRETATION_REVIEW_GUIDANCE,
    SELECTION_GUIDANCE, CORRECTION_GUIDANCE, VIDEO_INSTRUCTIONS["concise"], VIDEO_INSTRUCTIONS["concise_arrange"],
    SCHEMAS["visuals_verify"].model_json_schema(),
    SCHEMAS["concise"].model_json_schema(), SCHEMAS["concise_arrange"].model_json_schema(),
    list(CONTENT_TYPES.values()), {name: VIDEO_STYLES[name] for name in CONTENT_TYPES}])


def generation_identity(note_style):
    concise = note_style == "concise"
    return {"generation_version": LEGACY_FORMAT_VERSION if concise else FORMAT_VERSION,
            "generation_flow": generation_flow(note_style),
            "prompt_version": CONCISE_PROMPT_VERSION if concise else PROMPT_VERSION}


# 拒绝不兼容的生成流程或提示词快照，避免用新版逻辑续写旧任务。
def check_generation(config):
    identity = generation_identity(config.get("note_style"))
    if any(config.get(key) != value for key, value in identity.items()):
        raise AppError("generation_changed", "笔记生成规则已更新，请重新生成笔记。", 409)
