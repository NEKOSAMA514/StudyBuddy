import json
from ..analysis.llm import ModelClient
from ..analysis.concise_prompt import concise_messages
from ..analysis.inline_visuals import VISUAL_GUIDANCE
from .prompts import SYSTEM_DOCUMENT_PROMPT, DOCUMENT_INSTRUCTIONS, CONCISE_DOCUMENT_RULES, DOCUMENT_VISUAL_CHOICE
from .schemas import DOCUMENT_SCHEMAS


# 只定义文档请求消息与输出契约，发送、修正和取消复用共用模型客户端。
class DocumentModelClient(ModelClient):
    schemas = DOCUMENT_SCHEMAS

    def messages(self, operation, payload):
        if operation == "concise":
            payload = {**payload, **{key: [{"id": item["id"], "text": item["text"]} for item in payload[key]]
                                      for key in ("primary", "context") if key in payload}}
            return concise_messages(payload, self.settings.summary_prompt, CONCISE_DOCUMENT_RULES)
        rule = ("直接输出带约定标记的Markdown，不输出JSON或包裹全文的代码围栏。" if operation == "chapters" else
                "只输出符合Schema的JSON对象：" + json.dumps(self.schemas[operation].model_json_schema(), ensure_ascii=False))
        messages = [{"role": "system", "content": SYSTEM_DOCUMENT_PROMPT + "\n" + DOCUMENT_INSTRUCTIONS[operation] + "\n" + rule}]
        if self.settings.summary_prompt:
            messages.append({"role": "user", "content": "用户笔记补充要求：\n" + self.settings.summary_prompt})
        messages.append({"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))})
        if operation == "chapters" and any(c.get("primary") or c.get("facts") or c.get("material_ranges")
                                           for c in payload.get("chapters", [])):
            visual_rule = "\n" + DOCUMENT_VISUAL_CHOICE + "\n" + VISUAL_GUIDANCE + "\n如配图，在对应章正文后另起一行输出 <!-- visuals:[...] -->，数组用有效 JSON，不加代码围栏；无图省略整行。"
            # Leave minimum room for the body request if its configured budget is small.
            # Base this on the system prompt, not the material length, so batching stays predictable.
            if len(messages[0]["content"]) + len(visual_rule) + self.repair_input_reserve + 256 <= self.input_limit(operation, payload):
                messages[0]["content"] += visual_rule
        return messages
