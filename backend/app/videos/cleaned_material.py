"""按识别内容复用详尽视频笔记的本地清洗结果。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..util.json_io import replace_file
from .model_input import clean_detailed_evidence
from .versions import digest


CLEANING_VERSION = "v4"


def detailed_material(folder, ordered, *, persist):
    records = [{key: item[key] for key in ("id", "kind", "start_seconds", "end_seconds", "text")}
               for item in ordered]
    if not any(item["kind"] == "frame" for item in records):
        return records
    key = digest(records)
    path = folder / f"cleaned-material-{CLEANING_VERSION}-{key}.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        materials = cached["materials"]
        if cached["checksum"] == digest([key, materials]):
            return materials
    except (OSError, ValueError, KeyError, TypeError):
        pass

    materials = clean_detailed_evidence(records)
    if persist:
        folder.mkdir(parents=True, exist_ok=True)
        # 各写入者使用独立临时文件，预览和其他任务只能读到完整缓存。
        with TemporaryDirectory(dir=folder) as temporary:
            pending = Path(temporary) / path.name
            pending.write_text(json.dumps({"checksum": digest([key, materials]), "materials": materials},
                                          ensure_ascii=False, indent=2), encoding="utf-8")
            replace_file(pending, path)
    return materials
