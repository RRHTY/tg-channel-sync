"""单个历史任务的暂停边界、进度快照和补发范围。正常发送不创建定时器。"""
import asyncio
from time import monotonic

import database as db
from storage import recovery, delivery_batch
from .state import sync_state


class HistoryRun:
    def __init__(self):
        self.outcome = None
        self.scope = None
        self.request = None
        self.started = self.paused_at = self.idle = 0
        self.item_ids = None

    def begin(self, outcome, request):
        self.outcome = outcome
        self.request = request
        self.scope = self.item_ids = None
        self.started = monotonic()
        self.idle = self.paused_at = 0
        sync_state.update(paused=False, pause_requested=False, current_text="", current_link="", retrying=bool(request))

    async def bind(self, source, target):
        self.scope = (source, target, db.get_mapping_owner_id(target))
        if self.request:
            if self.request.scope != self.scope:
                raise ValueError("补发来源、接收方或账号不匹配，请检查历史同步参数")
            self.item_ids = await recovery.retry_ids(self.scope, self.request.ids)
        return self.item_ids

    async def finish(self):
        try:
            if self.scope and self.outcome.failed_ids:
                await recovery.save_failures(self.scope, self.outcome.failed_ids, sync_state["mode"])
        finally:
            sync_state["skipped"] = self.outcome.skipped
            sync_state["current"] = self.outcome.sent + self.outcome.failed + self.outcome.skipped + self.outcome.unmapped
            delivery_batch.reset_page()
            self.outcome = self.request = self.scope = self.item_ids = None
            sync_state.update(paused=False, pause_requested=False, retrying=False)

    def snapshot(self):
        data = sync_state.copy()
        result = self.outcome
        if result is None:
            return data
        done = result.sent + result.failed + result.skipped + result.unmapped
        elapsed = (self.paused_at or monotonic()) - self.started - self.idle
        total = data["total"]
        rate = done / elapsed if elapsed > 0 and done else 0
        data.update(sent=result.sent, failed=result.failed, skipped=result.skipped, unmapped=result.unmapped,
                    completed=done, elapsed=int(elapsed), per_minute=round(rate * 60, 1),
                    eta=int((total-done)/rate) if total > done >= 3 and rate and not data.get("discovering")
                    and not data.get("waiting") and not data.get("paused") else None)
        return data


run = HistoryRun()


async def checkpoint():
    """完成当前条或整组后暂停，禁止暂停期间进入下一次发送。"""
    if sync_state.get("pause_requested"):
        run.paused_at = monotonic()
        sync_state["paused"] = True
        try:
            while sync_state["pause_requested"] and not sync_state["stop_requested"]:
                await asyncio.sleep(0.2)
        finally:
            run.idle += monotonic() - run.paused_at
            run.paused_at = 0
            sync_state["paused"] = False
    if sync_state["stop_requested"]:
        raise asyncio.CancelledError
