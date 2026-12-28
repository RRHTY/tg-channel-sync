"""投递确认与消息去重映射；待确认状态与映射写入保持原事务边界。"""
from __future__ import annotations
import aiosqlite
from services.topics import current_topics
from storage import state
from storage.delivery_batch import delivery_query, invalidate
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
            "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ? AND target_topic_id = ?",
            (source_channel_id, source_msg_id, target_channel_id, owner_id, current_topics().destination),
        )

    await _run_in_db(action, commit=True)


def mapping_statement(source_channel_id, source_msg_id, target_channel_id, target_msg_id,
                      owner_id, overwrite, sender_identity):
    verb = "INSERT OR REPLACE" if overwrite else "INSERT OR IGNORE"
    key = (source_channel_id, source_msg_id, target_channel_id)
    topic = current_topics().destination
    if topic:
        return (f"{verb} INTO topic_message_mappings "
                "(source_channel_id,source_msg_id,target_channel_id,owner_user_id,target_topic_id,target_msg_id,sender_identity) "
                "VALUES (?,?,?,?,?,?,?)", (*key, owner_id, topic, target_msg_id, sender_identity))
    if target_channel_id == -1:
        return (f"{verb} INTO saved_message_mappings (owner_user_id,source_channel_id,source_msg_id,target_msg_id) "
                "VALUES (?,?,?,?)", (owner_id, source_channel_id, source_msg_id, target_msg_id))
    if owner_id:
        return (f"{verb} INTO dialog_message_mappings "
                "(owner_user_id,source_channel_id,source_msg_id,target_channel_id,target_msg_id) VALUES (?,?,?,?,?)",
                (owner_id, *key, target_msg_id))
    return (f"{verb} INTO message_mappings "
            "(source_channel_id,source_msg_id,target_channel_id,target_msg_id,sender_identity) VALUES (?,?,?,?,?)",
            (*key, target_msg_id, sender_identity))


async def _topic_mapping(source, mid, target):
    return await _fetchone(
        "SELECT target_msg_id,sender_identity FROM topic_message_mappings WHERE source_channel_id=? "
        "AND source_msg_id=? AND target_channel_id=? AND owner_user_id=? AND target_topic_id=?",
        (source, mid, target, get_mapping_owner_id(target), current_topics().destination),
    )


async def get_message_sender_identity(source_channel_id: int, source_msg_id: int, target_channel_id: int) -> str | None:
    if current_topics().destination:
        row = await _topic_mapping(source_channel_id, source_msg_id, target_channel_id)
        return row[1] if row else None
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
            # 页缓存只能减少常规查重。等待写锁期间另一条链路可能已经提交映射并释放占位。
            cursor = await conn.execute(*delivery_query(source_channel_id, target_channel_id, owner_id, unique_ids))
            existing = {r[0] for r in await cursor.fetchall()}
            pending_ids = [mid for mid in unique_ids if mid in existing]
            if pending_ids:
                raise MessageDeliveryPendingError(source_channel_id, target_channel_id, pending_ids)
        for mid in unique_ids:
            invalidate(source_channel_id, target_channel_id, owner_id, mid)
        await conn.executemany(
            "INSERT INTO message_sync_receipts "
            "(source_channel_id, source_msg_id, target_channel_id, owner_user_id, source_topic_id, target_topic_id, status, reason) "
            "VALUES (?, ?, ?, ?, ?, ?, 'sending', '') "
            "ON CONFLICT(source_channel_id, source_msg_id, target_channel_id, owner_user_id, target_topic_id) "
            "DO UPDATE SET source_topic_id=excluded.source_topic_id, status = 'sending', reason = '', updated_at = CURRENT_TIMESTAMP",
            [(source_channel_id, msg_id, target_channel_id, owner_id, current_topics().source, current_topics().destination)
             for msg_id in unique_ids],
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
        "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ? AND target_topic_id = ?",
        (source_channel_id, source_msg_id, target_channel_id, owner_id, current_topics().destination),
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
        "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ? AND target_topic_id = ?",
        [(reason, source_channel_id, int(msg_id), target_channel_id, owner_id, current_topics().destination) for msg_id in msg_ids],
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
        "WHERE source_channel_id = ? AND source_msg_id = ? AND target_channel_id = ? AND owner_user_id = ? AND target_topic_id = ?",
        [(source_channel_id, int(msg_id), target_channel_id, owner_id, current_topics().destination) for msg_id in msg_ids],
        commit=True,
    )


async def get_target_msg_id(source_channel_id: int, source_msg_id: int, target_channel_id: int) -> int | None:
    if current_topics().destination:
        row = await _topic_mapping(source_channel_id, source_msg_id, target_channel_id)
        return row[0] if row else None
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


async def get_all_target_msg_mappings(source_channel_id: int, source_msg_id: int):
    # 编辑沿用首次投递的位置。同群多个来源话题的规则不能把同一条编辑放大多次。
    rows = await _fetchall("""
        WITH copies(target, mid, kind, topic) AS (
          SELECT target_channel_id, target_msg_id, 'channel', 0 FROM message_mappings
          WHERE source_channel_id=? AND source_msg_id=? AND target_channel_id != -1
          UNION ALL SELECT -1, target_msg_id, 'saved', 0 FROM saved_message_mappings
          WHERE source_channel_id=? AND source_msg_id=? AND owner_user_id=?
          UNION ALL SELECT target_channel_id, target_msg_id, 'channel', target_topic_id FROM topic_message_mappings
          WHERE source_channel_id=? AND source_msg_id=? AND owner_user_id=0
        )
        SELECT target, mid, kind, topic FROM copies WHERE NOT EXISTS (
          SELECT 1 FROM channel_mappings cm WHERE cm.source_id=? AND cm.target_id=target
          AND (cm.source_topic_id=0 OR cm.source_topic_id=?)
          AND (CASE WHEN cm.target_topic_id=1 THEN 0 ELSE cm.target_topic_id END)=topic AND cm.enabled=0
        ) ORDER BY target,topic
    """, (source_channel_id, source_msg_id, source_channel_id, source_msg_id, get_mapping_owner_id(-1),
          source_channel_id, source_msg_id, source_channel_id, current_topics().source))
    return [row if row[3] else row[:3] for row in rows]


async def is_message_synced(source_channel_id: int, source_msg_id: int, target_channel_id: int) -> bool:
    return await get_target_msg_id(source_channel_id, source_msg_id, target_channel_id) is not None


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
    await _execute("DELETE FROM topic_message_mappings WHERE target_channel_id=? AND owner_user_id=0",
                   (target_channel_id,), commit=True)
    await _execute(
        "DELETE FROM message_mappings WHERE target_channel_id = ?",
        (target_channel_id,),
        commit=True,
    )
