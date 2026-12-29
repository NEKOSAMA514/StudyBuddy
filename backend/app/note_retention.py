"""在调用方的成功事务内淘汰超额的完整笔记，返回原任务供登记延迟清理。"""
from .note_marks import clear_marks
from .note_versions import note_versions


def retire_old_notes(session, kind, file_id):
    retired = note_versions(session, kind, file_id, retired=True)
    for task in retired:
        clear_marks(session, kind, [task.id])
        task.result = None
        task.config = {key: value for key, value in task.config.items() if key != "outline_preview"}
    return retired
