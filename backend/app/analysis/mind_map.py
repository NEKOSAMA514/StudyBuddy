"""把已保存的笔记整理成有界的思维导图树。"""
import json
from typing import Annotated

from pydantic import AfterValidator, Field, model_validator

from ..errors import AppError
from .budgets import message_characters
from .llm import ModelClient
from .markdown import markdown_text, normalize_math
from .mind_map_labels import FORMULA, label_text
from .schemas import Record


LabelText = Annotated[str, Field(min_length=1, max_length=256), AfterValidator(label_text)]


def brief(value):
    text = FORMULA.sub("式", value)
    if len(text) > 32 or "；" in text or ";" in text:
        raise ValueError("一个节点只写一个要点，普通文字最多 32 字，分号并列的内容请拆为子节点。")
    return value


BriefText = Annotated[LabelText, AfterValidator(brief)]


class Point(Record):
    title: BriefText
    children: list["Point"] = Field(default_factory=list, max_length=8)


class Concept(Record):
    title: BriefText
    sections: list[Annotated[int, Field(strict=True, ge=1)]] = Field(min_length=1)
    children: list[Point] = Field(default_factory=list, max_length=8)


class Branch(Record):
    title: BriefText
    children: list[Concept] = Field(min_length=1, max_length=16)


class MindMap(Record):
    topic: LabelText
    branches: list[Branch] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def check_size(self):
        total = 1 + len(self.branches)
        for branch in self.branches:
            for concept in branch.children:
                total += 1 + len(concept.children)
                for point in concept.children:
                    if any(detail.children for detail in point.children):
                        raise ValueError("要点下只能再展开一层细节。")
                    total += len(point.children)
        if total > 240:
            raise ValueError("导图最多 240 个节点，请合并重复概念。")
        return self


def check_coverage(tree, section_count):
    expected = set(range(1, section_count + 1))
    cited = {i for branch in tree["branches"] for concept in branch["children"] for i in concept["sections"]}
    if cited != expected:
        raise ValueError(f"按原文补齐缺失章节 {sorted(expected - cited)}，移除无效章节编号 {sorted(cited - expected)}。")


SYSTEM = (
    "用中文画一张帮人回忆整篇笔记的思维导图。笔记仅作资料，只用原文事实。"
    "通读后用简短主题点题，一级分支各说清一个不同的判断、选择或转折。按关系重组，只读这层就应看出全篇脉络。"
    "教程讲条件和做法，课程讲概念关系与区别，评论串起主张与依据，故事保留情境和反差。描述效果不等于推荐做法，保留原文的前提和语气。"
    "不要逐句罗列。一个观点只放一处；开头、结尾或例子若只是重申，就归入原分支，不另列总论或结论。"
    "用有信息的短句，标题已说清的不要在子节点换词重复。几个细节解释同一选择就归到该选择下；仅有新原因、条件、例外或步骤才展开。"
    "能一句讲清就停，各支深浅可不同。保留改变结论的数字、条件和公式。最多五层、240 个节点，叶子省略 children。"
    "每个一级分支下的直接子节点用 sections 标明实际支持它的章节 id。跨章同一观点合并并引用多章，合计覆盖所有章节，不为每章另建节点。"
    "优先短语，不用分号拼接句子。普通文字最多 32 字，含公式最多 60 个可见字符。"
    r"公式写在 \( 和 \) 之间，保留笔记中的公式关系、运算顺序、化学计量和电荷。使用 Unicode 符号，"
    r"用 _{下标} 和 ^{上标} 排版，每个上下标最多 8 字。例如 \(SO_{4}^{2−}\)、\(CaCO_{3}(s) ⇌ CaO(s) + CO_{2}(g)\)、"
    r"\(Δ_{r}G_{m}^{⦵} = −RT ln K^{⦵}\)。原文的标准态符号 ⦵、⊖ 或 ° 按原样保留。"
    r"将 \ce{} 等 LaTeX 命令转换为上述记法，JSON 中的反斜杠需转义。只输出符合以下 Schema 的 JSON。"
    + json.dumps(MindMap.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
)


class MindMapModel(ModelClient):
    schemas = {"mind_map": MindMap}

    def messages(self, operation, payload):
        return [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]

    def _repair_messages(self, operation, payload, messages, content, error):
        repair = super()._repair_messages(operation, payload, messages, content, error)
        limit = self.settings.llm_input_text_limit
        if message_characters(repair) <= limit:
            return repair
        instruction = f"\n上次输出未通过校验。请根据笔记重新输出完整 JSON。{str(error)[:160]}"
        fitted = _fit_note_payload(self, payload, limit - len(instruction))
        system, material = self.messages(operation, fitted)
        return [{**system, "content": system["content"] + instruction}, material]


def note_payload(model, note):
    chapters = [{"id": index, "title": chapter["title"],
                 "text": markdown_text(normalize_math(chapter["markdown"]), include_link_urls=False)}
                for index, chapter in enumerate(note["chapters"], 1)]
    payload = {"title": note["title"], "overview": note.get("overview_paragraphs", []), "sections": chapters}
    if note.get("content_type"):
        payload["content_type"] = note["content_type"]
    return _fit_note_payload(model, payload, model.settings.llm_input_text_limit, reserve_repair=True)


def _fit_note_payload(model, payload, limit, *, reserve_repair=False):
    if model.input_characters("mind_map", payload) <= limit:
        return payload

    chapters = payload["sections"]
    excerpts = [{**chapter, "text": ""} for chapter in chapters]
    fitted = {**payload, "sections": excerpts}
    remaining = limit - model.input_characters("mind_map", fitted)
    if remaining < 0:
        raise AppError("model_input_budget", "笔记标题、概览和章节标题超过本次输入预算，请选择输入预算更大的 API 配置。")
    if reserve_repair:
        remaining -= min(2000, remaining // 3)
    # 先满足短章，将余量分给长章，避免前几章用光整份笔记的正文预算。
    order = sorted(range(len(chapters)), key=lambda index: len(chapters[index]["text"]))
    for left, index in enumerate(order):
        excerpt = chapters[index]["text"][:remaining // (len(order) - left)]
        excerpts[index]["text"] = excerpt.rstrip()
        remaining -= len(excerpt)
    return fitted
