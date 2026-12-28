from dataclasses import asdict, dataclass


@dataclass
class SyncResult:
    sent: int = 0
    skipped: int = 0
    failed: int = 0
    unmapped: int = 0
    failed_batches: int = 0

    def __post_init__(self):
        # 不将长 ID 列表放进 SSE 和任务摘要。
        self.failed_ids = set()
        self.reasons = {}
        # 未读到的编号可能是空号，不计入实际发送失败条数。
        self.unread_ids = set()
        self.deferred_ids = set()
        self.read_range = None

    def explain(self, ids, error):
        # 仅保存简短说明；完整错误仍由日志展示。
        if isinstance(error, FileNotFoundError):
            detail = "媒体文件不存在"
        elif isinstance(error, PermissionError):
            detail = "文件访问权限不足"
        elif isinstance(error, Exception):
            detail = getattr(error, "ID", None) or type(error).__name__
        else:
            detail = error
        for mid in ids:
            self.reasons[mid] = str(detail)[:160]

    def record(self, result: str, count: int = 1, *, ids=()) -> None:
        if result == "failed":
            self.failed_ids.update(mid for mid in ids if mid > 0)
        field = {"sent_mapped": "sent", "skipped": "skipped", "sent_unmapped": "unmapped"}.get(result, "failed")
        setattr(self, field, getattr(self, field) + count)

    def snapshot(self, *, error: str = "", stopped: bool = False) -> dict:
        if stopped:
            status = "stopped"
        elif error or self.failed or self.failed_batches or self.unmapped:
            status = "partial_failed" if self.sent or self.unmapped else "failed"
        else:
            status = "completed"
        label = {"completed": "同步完成", "partial_failed": "未全部成功", "failed": "同步失败", "stopped": "已中断"}[status]
        return {**asdict(self), "status": status, "label": label, "error": error}
