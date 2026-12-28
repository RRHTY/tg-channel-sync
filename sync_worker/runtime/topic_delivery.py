"""同一进程内串行处理相交的话题副本，跨连接最终以 SQLite 的原子占位为准。"""
import asyncio
from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter, TelegramUnauthorizedError
from pyrogram.errors import BadRequest, Forbidden, FloodWait

import database as db
from services.topics import current_topics, mapping_scope
from .state import DeliveryGuard

_inflight = {}
_submission = ContextVar("topic_submission", default=None)
REJECTED = (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter, TelegramUnauthorizedError,
            BadRequest, Forbidden, FloodWait)


@asynccontextmanager
async def _turn(source, target, ids):
    # 一次认领整组。遇到交集时先等对方提交映射，不持有部分成员，因此相册间不会互相等待。
    prefix = (source, target, db.get_mapping_owner_id(target), current_topics().destination)
    keys = [(*prefix, mid) for mid in ids]
    while busy := next((_inflight[key] for key in keys if key in _inflight), None):
        await busy.wait()
    done = asyncio.Event()
    _inflight.update(dict.fromkeys(keys, done))
    try:
        yield
    finally:
        for key in keys:
            _inflight.pop(key, None)
        done.set()


def history_turn(source, target, group):
    topics = current_topics()
    if not (topics.source or topics.target):
        return nullcontext()
    return _turn(source, target, (msg.id for msg in group))


@asynccontextmanager
async def realtime_turn(mapping, source, ids):
    with mapping_scope(mapping):
        async with _turn(source, mapping["target_id"], ids):
            yield


def mapped_turn(mapping, source, ids):
    if not (mapping.get("source_topic_id") or mapping.get("target_topic_id")):
        return nullcontext()
    return realtime_turn(mapping, source, ids)


class TopicSubmission:
    """准备媒体不占用回执。请求发出后只允许明确拒绝的投递切换账号。"""

    def __init__(self, source, target, ids):
        self.guard = DeliveryGuard(source, target, ids)
        self.submitted = False

    async def send(self, action, **_):
        await self.guard.reserve()
        self.submitted = True
        try:
            return await action()
        except REJECTED:
            self.submitted = False
            await self.guard.release()
            raise

    async def unconfirmed(self, reason):
        if self.submitted:
            await self.guard.mark_unconfirmed(reason)


def submission(mapping, source, ids):
    if not (mapping.get("source_topic_id") or mapping.get("target_topic_id")):
        return None
    return TopicSubmission(source, mapping["target_id"], ids)


def use_submission(attempt):
    return _bind_submission(attempt) if attempt else nullcontext()


@contextmanager
def _bind_submission(attempt):
    token = _submission.set(attempt)
    try:
        yield
    finally:
        _submission.reset(token)


def realtime_sender(default):
    """仅替换最后的发送调用。下载、文件准备和非话题链路沿用现有策略。"""
    attempt = _submission.get()
    return attempt.send if attempt else default


def may_switch_sender(error):
    attempt = _submission.get()
    return not attempt or (not attempt.submitted and isinstance(error, REJECTED))
