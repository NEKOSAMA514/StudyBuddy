import hashlib
import json
from functools import lru_cache
from types import SimpleNamespace
from .prompts import SYSTEM_SUMMARY_PROMPT, VIDEO_INSTRUCTIONS
from .schemas import SCHEMAS
from ..analysis.budgets import OUTPUT_TOKENS

# 版本由实际提示词、预算和输出结构计算，纯说明注释不改变任务兼容身份。
PROMPT_VERSION = "video-notes-v14-styles-characters-" + hashlib.sha256(
    json.dumps([SYSTEM_SUMMARY_PROMPT, VIDEO_INSTRUCTIONS, OUTPUT_TOKENS, {key: schema.model_json_schema() for key, schema in SCHEMAS.items()}],
               sort_keys=True, ensure_ascii=False).encode("utf-8")
).hexdigest()[:12]


# 简洁模式保留已有任务、检查点及生成键所使用的身份。
CONCISE_PROMPT_VERSION = "video-notes-v14-styles-characters-4b731b03c823"
GLOBAL_GENERATION_VERSION = 5
GLOBAL_FLOW_VERSION = "video-flow-v22-segment-summaries"


@lru_cache(maxsize=1)
def global_prompt_version():
    from .global_planning import configure_global_model
    model = SimpleNamespace()
    configure_global_model(model)
    schemas = {key: schema.model_json_schema() for key, schema in model.schemas.items()}
    payload = json.dumps([SYSTEM_SUMMARY_PROMPT, model.system_prompt, model.instructions, OUTPUT_TOKENS, schemas],
                         sort_keys=True, ensure_ascii=False).encode("utf-8")
    return "video-notes-v5-global-" + hashlib.sha256(payload).hexdigest()[:12]


def generation_identity(style):
    if style == "concise":
        return {"generation_version": 4, "generation_flow": "video-flow-v20-30-minute-segments",
                "prompt_version": CONCISE_PROMPT_VERSION}
    return {"generation_version": GLOBAL_GENERATION_VERSION, "generation_flow": GLOBAL_FLOW_VERSION,
            "prompt_version": global_prompt_version()}


def compatible_generation(config):
    concise = config.get("note_style") == "concise"
    expected = generation_identity("concise" if concise else "detailed")
    keys = ("generation_flow", "prompt_version") if concise else expected
    return all(config.get(key) == expected[key] for key in keys)


# 拒绝不兼容的生成流程或提示词快照，避免用新版逻辑续写旧任务。
def check_generation(config):
    from ..errors import AppError
    if not compatible_generation(config):
        raise AppError("generation_changed", "笔记生成规则已更新，请重新生成笔记。", 409)


# 视频身份保留原 JSON 序列化和前 16 位摘要，与文档完整哈希分别维护。
def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
