"""投递确认与消息去重映射；待确认状态与映射写入保持原事务边界。"""
from __future__ import annotations
import aiosqlite
from storage import state
from storage.delivery_batch import invalidate
from storage.connection import (
    _run_in_db,
    _fetchall,
    _fetchone,
    _execute,
    _executemany,
)
from storage.accounts import (
    get_mapping_owner_id,
    _delivery_owner_id,
    _require_saved_owner,
)


class MessageDeliveryPendingError(RuntimeError):
    def __init__(self, source_id: int, target_id: int, msg_ids: list[int]):
        self.source_id = source_id
        self.target_id = target_id
        self.msg_ids = msg_ids
        super().__init__(f"消息回执异常: 源 {source_id}，目标 {target_id}，消息 {msg_ids}")


async def save_msg_mapping(
    source_channel_id: int,
    source_msg_id: int,
    target_channel_id: int,
    target_msg_id: int,
    overwrite: bool = False,
    owner_user_id: int | None = None,
    sender_identity: str | None = None,
):
    owner_id = _delivery_owner_id(target_channel_id, owner_user_id)
    if target_channel_id == -1:
        _require_saved_owner(owner_id)
    sql, mapping_params = mapping_statement(source_channel_id, source_msg_id, target_channel_id, target_msg_id,
                                            owner_id, overwrite, sender_identity)
    async def action(conn: aiosqlite.Connection):
        await conn.execute(sql, mapping_params)
        invalidate(source_channel_id, target_channel_id, owner_id, source_msg_id)
        await conn.execute(
            "DELETE FROM message_sync_receipts "
            "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ?",
            (source_channel_id, source_msg_id, target_channel_id, owner_id),
        )

    await _run_in_db(action, commit=True)


def mapping_statement(source_channel_id, source_msg_id, target_channel_id, target_msg_id,
                      owner_id, overwrite, sender_identity):
    sql = (
        "INSERT OR REPLACE INTO message_mappings "
        "(source_channel_id, source_msg_id, target_channel_id, target_msg_id, sender_identity) VALUES (?, ?, ?, ?, ?)"
        if overwrite
        else
        "INSERT OR IGNORE INTO message_mappings "
        "(source_channel_id, source_msg_id, target_channel_id, target_msg_id, sender_identity) VALUES (?, ?, ?, ?, ?)"
    )
    if target_channel_id == -1:
        sql = (
            ("INSERT OR REPLACE" if overwrite else "INSERT OR IGNORE")
            + " INTO saved_message_mappings (owner_user_id, source_channel_id, source_msg_id, target_msg_id) VALUES (?, ?, ?, ?)"
        )
        mapping_params = (owner_id, source_channel_id, source_msg_id, target_msg_id)
    elif owner_id:
        sql = (
            ("INSERT OR REPLACE" if overwrite else "INSERT OR IGNORE")
            + " INTO dialog_message_mappings (owner_user_id, source_channel_id, source_msg_id, target_channel_id, target_msg_id) "
            "VALUES (?, ?, ?, ?, ?)"
        )
        mapping_params = (owner_id, source_channel_id, source_msg_id, target_channel_id, target_msg_id)
    else:
        mapping_params = (source_channel_id, source_msg_id, target_channel_id, target_msg_id, sender_identity)
    return sql, mapping_params


async def get_message_sender_identity(source_channel_id: int, source_msg_id: int, target_channel_id: int) -> str | None:
    if target_channel_id == -1:
        owner_id = get_mapping_owner_id(-1)
        return f"user:{owner_id}" if owner_id else None
    row = await _fetchone(
        "SELECT sender_identity FROM message_mappings WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ?",
        (source_channel_id, source_msg_id, target_channel_id),
    )
    return row[0] if row else None


async def prepare_message_delivery(
    source_channel_id: int,
    target_channel_id: int,
    msg_ids: list[int],
    force: bool = False,
    owner_user_id: int | None = None,
) -> None:
    owner_id = _delivery_owner_id(target_channel_id, owner_user_id)
    if target_channel_id == -1:
        _require_saved_owner(owner_id)
    unique_ids = list(dict.fromkeys(int(msg_id) for msg_id in msg_ids))
    if not unique_ids:
        return

    async def action(conn: aiosqlite.Connection):
        # Reserve the entire group before any Telegram operation, including across connections.
        await conn.execute("BEGIN IMMEDIATE")
        if not force:
            placeholders = ",".join("?" for _ in unique_ids)
            cursor = await conn.execute(
                "SELECT source_msg_id FROM message_sync_receipts WHERE source_channel_id=? "
                f"AND target_channel_id=? AND owner_user_id=? AND source_msg_id IN ({placeholders})",
                (source_channel_id, target_channel_id, owner_id, *unique_ids),
            )
            existing = {r[0] for r in await cursor.fetchall()}
            pending_ids = [mid for mid in unique_ids if mid in existing]
            if pending_ids:
                raise MessageDeliveryPendingError(source_channel_id, target_channel_id, pending_ids)
        for mid in unique_ids:
            invalidate(source_channel_id, target_channel_id, owner_id, mid)
        await conn.executemany(
            "INSERT INTO message_sync_receipts "
            "(source_channel_id, source_msg_id, target_channel_id, owner_user_id, status, reason) "
            "VALUES (?, ?, ?, ?, 'sending', '') "
            "ON CONFLICT(source_channel_id, source_msg_id, target_channel_id, owner_user_id) "
            "DO UPDATE SET status = 'sending', reason = '', updated_at = CURRENT_TIMESTAMP",
            [(source_channel_id, msg_id, target_channel_id, owner_id) for msg_id in unique_ids],
        )

    await _run_in_db(action, commit=True)


async def get_message_delivery(
    source_channel_id: int,
    source_msg_id: int,
    target_channel_id: int,
    owner_user_id: int | None = None,
) -> dict | None:
    owner_id = _delivery_owner_id(target_channel_id, owner_user_id)
    if target_channel_id == -1 and owner_id <= 0:
        return None
    row = await _fetchone(
        "SELECT status, reason FROM message_sync_receipts "
        "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ?",
        (source_channel_id, source_msg_id, target_channel_id, owner_id),
    )
    return {"state": row[0], "reason": row[1]} if row else None


async def mark_message_delivery_unconfirmed(
    source_channel_id: int,
    target_channel_id: int,
    msg_ids: list[int],
    reason: str,
    owner_user_id: int | None = None,
) -> None:
    owner_id = _delivery_owner_id(target_channel_id, owner_user_id)
    if target_channel_id == -1:
        _require_saved_owner(owner_id)
    await _executemany(
        "UPDATE message_sync_receipts SET status = 'unconfirmed', reason = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ?",
        [(reason, source_channel_id, int(msg_id), target_channel_id, owner_id) for msg_id in msg_ids],
        commit=True,
    )
    state.review_revision += 1


async def release_message_delivery(
    source_channel_id: int,
    target_channel_id: int,
    msg_ids: list[int],
    owner_user_id: int | None = None,
) -> None:
    owner_id = _delivery_owner_id(target_channel_id, owner_user_id)
    if target_channel_id == -1:
        _require_saved_owner(owner_id)
    await _executemany(
        "DELETE FROM message_sync_receipts "
        "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ?",
        [(source_channel_id, int(msg_id), target_channel_id, owner_id) for msg_id in msg_ids],
        commit=True,
    )


async def get_target_msg_id(source_channel_id: int, source_msg_id: int, target_channel_id: int) -> int | None:
    if target_channel_id != -1 and (owner := get_mapping_owner_id(target_channel_id)):
        row = await _fetchone(
            "SELECT target_msg_id FROM dialog_message_mappings WHERE owner_user_id = ? "
            "AND source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ?",
            (owner, source_channel_id, source_msg_id, target_channel_id),
        )
        return row[0] if row else None
    if target_channel_id == -1:
        owner_id = get_mapping_owner_id(-1)
        if owner_id <= 0:
            return None
        row = await _fetchone(
            "SELECT target_msg_id FROM saved_message_mappings WHERE owner_user_id = ? AND source_channel_id = ? AND source_msg_id = ?",
            (owner_id, source_channel_id, source_msg_id),
        )
        return row[0] if row else None
    row = await _fetchone(
        "SELECT target_msg_id FROM message_mappings "
        "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ?",
        (source_channel_id, source_msg_id, target_channel_id),
    )
    return row[0] if row else None


async def get_all_target_msg_mappings(source_channel_id: int, source_msg_id: int) -> list[tuple[int, int, str]]:
    return await _fetchall(
        "SELECT mm.target_channel_id, mm.target_msg_id, COALESCE(cm.target_type, 'channel') "
        "FROM message_mappings AS mm "
        "LEFT JOIN channel_mappings AS cm "
        "ON cm.source_id = mm.source_channel_id AND cm.target_id = mm.target_channel_id "
        "WHERE mm.source_channel_id = ? AND mm.source_msg_id = ? AND mm.target_channel_id != -1 AND COALESCE(cm.enabled, 1) = 1 "
        "UNION ALL SELECT -1, sm.target_msg_id, 'saved' FROM saved_message_mappings sm "
        "LEFT JOIN channel_mappings cm ON cm.source_id = sm.source_channel_id AND cm.target_id = -1 "
        "WHERE sm.source_channel_id = ? AND sm.source_msg_id = ? AND sm.owner_user_id = ? AND COALESCE(cm.enabled, 1) = 1 ORDER BY 1",
        (source_channel_id, source_msg_id, source_channel_id, source_msg_id, get_mapping_owner_id(-1)),
    )


async def is_message_synced(source_channel_id: int, source_msg_id: int, target_channel_id: int) -> bool:
    if target_channel_id == -1 or get_mapping_owner_id(target_channel_id):
        return await get_target_msg_id(source_channel_id, source_msg_id, target_channel_id) is not None
    row = await _fetchone(
        "SELECT 1 FROM message_mappings WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ?",
        (source_channel_id, source_msg_id, target_channel_id),
    )
    return row is not None


async def get_dialog_output_ids(owner, peer, first_id, last_id):
    """一次范围查询排除程序已投递的消息，双向规则不会回传或串到其他私聊。"""
    if peer == owner:
        rows = await _fetchall(
            "SELECT target_msg_id FROM saved_message_mappings WHERE owner_user_id = ? AND target_msg_id BETWEEN ? AND ?",
            (owner, first_id, last_id),
        )
    else:
        rows = await _fetchall(
            "SELECT target_msg_id FROM dialog_message_mappings WHERE owner_user_id = ? AND target_channel_id = ? "
            "AND target_msg_id BETWEEN ? AND ?", (owner, peer, first_id, last_id),
        )
    return {row[0] for row in rows}


async def delete_message_mappings_for_target(target_channel_id: int) -> None:
    if target_channel_id == -1:
        owner_id = _require_saved_owner(get_mapping_owner_id(-1))
        await _execute("DELETE FROM saved_message_mappings WHERE owner_user_id = ?", (owner_id,), commit=True)
        return
    await _execute(
        "DELETE FROM message_mappings WHERE target_channel_id = ?",
        (target_channel_id,),
        commit=True,
    )
