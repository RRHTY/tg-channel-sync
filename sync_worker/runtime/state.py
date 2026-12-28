from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from pyrogram.errors import BadRequest, FloodPremiumWait, FloodWait, Forbidden, SlowmodeWait

import database as db
from storage import delivery_batch
from services.message_senders import SentResult, sender_identity
from app_paths import temp_dir
from services.topics import thread_kwargs
from .flood_wait import wait_for_flood


TEMP_DIR = str(temp_dir())
sync_state = {
    "is_syncing": False,
    "mode": "",
    "total": 0,
    "current": 0,
    "current_text": "",
    "current_link": "",
    "skipped": 0,
    "unmapped": 0,
    "stop_requested": False,
    "source_id_raw": "",
    "target_id_raw": "",
    "delay": 5,
    "start_id": "",
    "end_id": "",
    "json_path": "",
    "json_source_username": "",
    "sender": "bot",
    "force_send": False,
    "hash_perturb": False,
    "clone_fallback_to_user": True,
}


class SyncDeliveryPendingError(db.MessageDeliveryPendingError):
    pass


class SyncMappingPersistenceError(RuntimeError):
    def __init__(self, source_id, target_id, msg_id, target_msg_id):
        self.source_id = source_id
        self.target_id = target_id
        self.msg_id = msg_id
        self.target_msg_id = target_msg_id
        super().__init__(f"消息已发送，但映射保存失败: 源 {source_id}/{msg_id}，目标 {target_id}/{target_msg_id}")


class DeliveryClient:
    def __init__(self, client, guard):
        self._client = client
        self._guard = guard

    def __getattr__(self, name):
        method = getattr(self._client, name)
        if name == "invoke":
            async def invoke(*args, **kwargs):
                query = args[0] if args else kwargs.get("query")
                # 原样转发和自定义富消息都走原始 RPC。解析 peer、构造请求时尚未投递，
                # 只有真正调用 invoke 才能预留消息，不能拦截前置的上传或查找请求。
                name = type(query).__name__
                if name.startswith("Send") or name in {"ForwardMessages", "messages.sendMessage"}:
                    return await self._guard.send(lambda: method(*args, **kwargs), client=self._client)
                return await method(*args, **kwargs)

            return invoke
        if name.startswith(("send_", "copy_")) and name not in {"send_code", "send_recovery_code", "send_chat_action"}:
            async def send(*args, **kwargs):
                # 同一投递走备用账号或上传池时也必须保留目标话题。
                kwargs.update(thread_kwargs())
                return await self._guard.send(lambda: method(*args, **kwargs), client=self._client)

            return send
        return method


class DeliveryGuard:
    def __init__(self, source_id, target_id, msg_ids, force_send=False, owner_user_id=None):
        self.source_id = source_id
        self.target_id = target_id
        self.msg_ids = list(dict.fromkeys(int(msg_id) for msg_id in msg_ids))
        self.force_send = force_send
        self.owner_user_id = db.get_mapping_owner_id(target_id) if owner_user_id is None else int(owner_user_id)
        self._prepared = False
        self._has_result = False
        self._result = None
        self._unconfirmed = False
        self.sender_identity = None

    def wrap_client(self, client):
        if isinstance(client, DeliveryClient):
            if client._guard is self:
                return client
            client = client._client
        return DeliveryClient(client, self)

    @property
    def reserved(self):
        return self._prepared

    @property
    def mapping_kwargs(self):
        values = {"owner_user_id": self.owner_user_id}
        if self.sender_identity is not None:
            values["sender_identity"] = self.sender_identity
        return values

    async def reserve(self):
        """在发送前原子占位；机器人批量复制可能使用多个底层请求，按整次投递只预留一次。"""
        if self._prepared:
            return
        try:
            await db.prepare_message_delivery(
                self.source_id, self.target_id, self.msg_ids,
                force=self.force_send, owner_user_id=self.owner_user_id,
            )
        except db.MessageDeliveryPendingError as exc:
            raise SyncDeliveryPendingError(exc.source_id, exc.target_id, exc.msg_ids) from exc
        self._prepared = True

    async def send(self, action: Callable[[], Awaitable[object]], *, client=None):
        if self._unconfirmed:
            raise SyncDeliveryPendingError(self.source_id, self.target_id, self.msg_ids)
        if self._has_result:
            return self._result
        while True:
            await self.reserve()
            try:
                self._result = await action()
                break
            except (FloodWait, FloodPremiumWait, SlowmodeWait) as exc:
                # 明确未送达，先撤销占位；等待期间停止或退出也能从此处续传。
                await self.release()
                await wait_for_flood(max(1, int(exc.value)), self.msg_ids[0], sync_state)
            except (BadRequest, Forbidden, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter):
                if client is not None:
                    await self.release()
                raise
        if isinstance(self._result, SentResult):
            self.sender_identity = self._result.sender_identity
            self._result = self._result.value
        elif client is not None:
            self.sender_identity = sender_identity(client)
        self._has_result = True
        return self._result

    async def mark_unconfirmed(self, reason: str) -> None:
        # The same operation must remain blocked even if persistence fails or it began with force.
        self._unconfirmed = True
        self._prepared = False
        self._has_result = False
        self._result = None
        await db.mark_message_delivery_unconfirmed(
            self.source_id, self.target_id, self.msg_ids, reason, owner_user_id=self.owner_user_id,
        )

    async def release(self) -> None:
        await db.release_message_delivery(
            self.source_id, self.target_id, self.msg_ids, owner_user_id=self.owner_user_id,
        )
        self._unconfirmed = False
        self._prepared = False
        self._has_result = False
        self._result = None


def start_sync_session(
    mode: str,
    sender: str,
    source_id_raw: str,
    target_id_raw: str,
    delay: float,
    start_id: int,
    end_id: int,
    json_path: str,
    force_send: bool,
    json_source_username: str,
    hash_perturb: bool = False,
    clone_fallback_to_user: bool = True,
) -> None:
    sync_state.update(
        {
            "is_syncing": True,
            "mode": mode.upper(),
            "source_id_raw": source_id_raw,
            "target_id_raw": target_id_raw,
            "delay": delay,
            "start_id": start_id,
            "end_id": end_id,
            "json_path": json_path,
            "json_source_username": json_source_username,
            "sender": sender,
            "current": 0,
            "skipped": 0,
            "unmapped": 0,
            "total": 0,
            "stop_requested": False,
            "result": None,
            "discovering": False, "waiting": False,
            "force_send": force_send,
            "hash_perturb": hash_perturb,
            "clone_fallback_to_user": clone_fallback_to_user,
        }
    )


def finish_sync_session() -> None:
    sync_state["is_syncing"] = False
    sync_state["stop_requested"] = False


async def update_state_and_check_skip(source_id, target_id, msg_id, text, force_send=False, owner_user_id=None):
    sync_state["current"] += 1
    sync_state["current_link"] = f"t.me/c/{str(source_id)[4:]}/{msg_id}" if str(source_id).startswith("-100") else ""
    sync_state["current_text"] = text
    if not force_send:
        owner = db.get_mapping_owner_id(target_id) if owner_user_id is None else owner_user_id
        cached = delivery_batch.lookup(source_id, target_id, owner, msg_id)
        if cached is not None:
            if cached[0] not in ("mapped", "new"):
                raise SyncDeliveryPendingError(source_id, target_id, [msg_id])
            if cached[0] == "mapped":
                sync_state["skipped"] += 1
                return True
            return False
        if await db.get_message_delivery(source_id, msg_id, target_id, owner_user_id=owner_user_id):
            raise SyncDeliveryPendingError(source_id, target_id, [msg_id])
        if await db.is_message_synced(source_id, msg_id, target_id):
            sync_state["skipped"] += 1
            mode_label = sync_state.get("mode", "SYNC") or "SYNC"
            source_label = source_id if source_id else "JSON"
            await db.add_msg_log(f"{mode_label}_SKIP_DUP", f"源:[{source_label}] 消息ID:{msg_id} | 已命中重复检查，跳过发送")
            return True
    return False


async def record_success(source_id, target_id, msg_id, target_msg_id, force_send=False, owner_user_id=None, sender_identity=None):
    owner_id = db.get_mapping_owner_id(target_id) if owner_user_id is None else int(owner_user_id)
    for attempt in range(3):
        try:
            await db.save_msg_mapping(
                source_id, msg_id, target_id, target_msg_id,
                overwrite=force_send, owner_user_id=owner_id,
                **({"sender_identity": sender_identity} if sender_identity is not None else {}),
            )
            return
        except sqlite3.Error as exc:
            if attempt == 2:
                raise SyncMappingPersistenceError(source_id, target_id, msg_id, target_msg_id) from exc
            await asyncio.sleep(0.1 * (attempt + 1))


def count_unmapped_group() -> None:
    """累计"已发送但拿不到新消息 ID"的媒体组，供任务结束汇总提示重复发送风险。"""
    sync_state["unmapped"] = int(sync_state.get("unmapped", 0) or 0) + 1
