"""集中调整生成预算。文字按 Python 字符数统计，输出上限单位为 Token。"""
import json

# 各阶段统一统计输入文字；不计材料 JSON 包装和来源定位元数据。
DEFAULT_INPUT_TEXT_LIMIT = 25000

OUTPUT_TOKENS = {"outline": 32768, "extract": 32768,
                 "chapters": 32768, "overview": 16384, "issue_quotes": 32768,
                 "mind_map": 32768, "connection_test": 1024}


# 导图单独生成，调整它的上限不改变笔记任务、提示词和检查点的身份。
def note_output_tokens(tokens):
    return {key: value for key, value in tokens.items() if key != "mind_map"}


NOTE_OUTPUT_TOKENS = note_output_tokens(OUTPUT_TOKENS)

# 文档小章节合批时预留的输出空间，不限制正文实际长度。
OUTPUT_BUDGET_RATIO = 0.8

# 文档正文每批最多合并的章节数。
MAX_BATCH_CHAPTERS = 5


def video_body_limit(settings):
    override = settings.llm_video_body_input_text_limit
    return settings.llm_input_text_limit if override is None else min(override, settings.llm_input_text_limit)


def video_request_limit(settings, operation, payload):
    if operation == "chapters" or (operation == "extract" and "writing_strategy" in payload):
        return video_body_limit(settings)
    return settings.llm_input_text_limit


def task_budgets(settings):
    return {"llm_input_text_limit": settings.llm_input_text_limit,
            "llm_output_tokens": note_output_tokens(settings.llm_output_tokens)}


# 恢复任务保存的输入输出预算，旧快照缺少输出配置时使用固定兼容默认值。
def restore_task_budgets(settings, config):
    from dataclasses import replace
    return replace(settings,
                   llm_input_text_limit=config["llm_input_text_limit"],
                   llm_video_body_input_text_limit=config.get("llm_video_body_input_text_limit"),
                   llm_output_tokens=OUTPUT_TOKENS | config.get("llm_output_tokens", {}))


def _text_characters(value):
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(_text_characters(item) for item in value)
    if isinstance(value, dict):
        return sum(_text_characters(item) for key, item in value.items()
                   if key not in {"id", "anchors", "kind", "label", "source_labels", "source_label",
                                  "image_name", "timestamp_basis", "format", "locator"}
                   and not key.endswith(("_id", "_ids")))
    return 0


# 计量真正发送的系统与材料文字，排除 JSON 包装及来源编号等元数据。
def message_characters(messages):
    total = 0
    for message in messages:
        content = message["content"]
        if message["role"] == "system":
            total += len(content)
            continue
        candidate = content.strip()
        if candidate.startswith("```") and candidate.endswith("```"):
            candidate = candidate.partition("\n")[2].rsplit("```", 1)[0].strip()
        try:
            value = json.loads(candidate)
        except (ValueError, RecursionError):
            total += len(content)
        else:
            total += _text_characters(value)
    return total
