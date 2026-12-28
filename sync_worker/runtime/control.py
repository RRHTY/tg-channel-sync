"""单个历史任务的暂停边界、进度快照和补发范围。正常发送不创建定时器。"""
import asyncio
from time import monotonic

import database as db
from services.topics import review_scope
from storage import recovery, delivery_batch
from .state import sync_state


class HistoryRun:
    def __init__(self):
        self.outcome = None
        self.scope = None
        self.request = None
        self.started = self.paused_at = self.idle = 0
        self.item_ids = None
        self.wake = None
        self.listeners = set()

    def begin(self, outcome, request):
        self.outcome = outcome
        self.wake = asyncio.Event()
        self.request = request
        self.scope = self.item_ids = None
        self.started = monotonic()
        self.idle = self.paused_at = 0
        sync_state.update(paused=False, pause_requested=False, current_text="", current_link="", retrying=bool(request))

    def notify(self):
        for listener in self.listeners:
            listener.set()

    def interrupt(self):
        # 仅唤醒等待，不取消在途的 Telegram 投递。
        if self.wake:
            self.wake.set()
        self.notify()

    async def interval(self, seconds):
        """暂停占用的时间也算发送间隔。继续时只补足剩余时间。"""
        if self.wake is None:
            return await asyncio.sleep(seconds)
        deadline = monotonic() + seconds
        while True:
            await checkpoint()
            remaining = deadline - monotonic()
            if remaining <= 0:
                return
            self.wake.clear()
            timer = asyncio.get_running_loop().call_later(remaining, self.wake.set)
            try:
                await self.wake.wait()
            finally:
                timer.cancel()

    async def bind(self, source, target):
        self.scope = review_scope(source, target, db.get_mapping_owner_id(target))
        if self.request:
            if self.request.scope != self.scope:
                raise ValueError("补发来源、接收方或账号不匹配，请检查历史同步参数")
            self.item_ids = await recovery.retry_ids(self.scope, self.request.ids)
        return self.item_ids

    def explain(self, source, target, ids, error):
        if self.outcome and self.scope and self.scope[:2] == (source, target):
            self.outcome.explain(ids, error)

    async def finish(self):
        try:
            result = self.outcome
            if self.scope and (result.failed_ids or result.unread_ids or result.deferred_ids or
                               (result.read_range and recovery.has_unread(self.scope))):
                await recovery.save_failures(
                    self.scope, result.failed_ids, sync_state["mode"], result.reasons, sync_state.get("params"),
                    unread=result.unread_ids | result.deferred_ids, checked=result.read_range,
                )
        finally:
            sync_state["last_scope"] = "/".join(map(str, self.scope)) if self.scope else ""
            sync_state["skipped"] = self.outcome.skipped
            sync_state["current"] = self.outcome.sent + self.outcome.failed + self.outcome.skipped + self.outcome.unmapped
            self.wake = None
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
        run.notify()
        try:
            while sync_state["pause_requested"] and not sync_state["stop_requested"]:
                run.wake.clear()
                await run.wake.wait()
        finally:
            run.idle += monotonic() - run.paused_at
            run.paused_at = 0
            sync_state["paused"] = False
            run.notify()
    if sync_state["stop_requested"]:
        raise asyncio.CancelledError
