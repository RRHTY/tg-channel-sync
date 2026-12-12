"""频道映射与公开频道轮询位置；负责映射查询和配置保存。"""
from __future__ import annotations
import aiosqlite
from storage.connection import (
    _run_in_db,
    _fetchall,
    _fetchone,
    _execute,
)
from storage.accounts import (
    get_mapping_owner_id,
    _require_saved_owner,
)


async def add_channel_mapping(
    source_id: int,
    target_id: int,
    realtime_sender: str = "bot",
    realtime_fallback_to_user: bool = True,
    realtime_hash_perturb: bool = False,
    source_mode: str = "bot",
    source_ref: str = "",
    last_polled_message_id: int = 0,
    target_type: str = "channel",
    dialog_owner: int = 0,
):
    realtime_sender = "user" if str(realtime_sender).strip() == "user" else "bot"
    source_mode = "public_user" if str(source_mode).strip() == "public_user" else "bot"
    source_ref = str(source_ref or "").strip().lstrip("@")
    target_type = target_type if target_type in ("saved", "private") else "channel"
    saved_target = target_id == -1
    owner_id = _require_saved_owner(get_mapping_owner_id(-1)) if saved_target else 0
    cursor = max(0, int(last_polled_message_id or 0))
    sql = (
        "INSERT INTO channel_mappings "
        "(source_id, target_id, realtime_sender, realtime_fallback_to_user, realtime_hash_perturb, "
        "source_mode, source_ref, last_polled_message_id, target_type, dialog_owner) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(source_id, target_id) DO UPDATE SET "
        "realtime_sender = excluded.realtime_sender, "
        "realtime_fallback_to_user = excluded.realtime_fallback_to_user, "
        "realtime_hash_perturb = excluded.realtime_hash_perturb, "
        "source_mode = excluded.source_mode, "
        "source_ref = excluded.source_ref, "
        "target_type = excluded.target_type, dialog_owner = excluded.dialog_owner"
    )
    params = (
        source_id,
        target_id,
        realtime_sender,
        1 if realtime_fallback_to_user else 0,
        1 if realtime_hash_perturb else 0,
        source_mode,
        source_ref,
        0 if saved_target else cursor,
        target_type,
        dialog_owner,
    )

    async def action(conn: aiosqlite.Connection):
        existing = await (await conn.execute(
            "SELECT 1 FROM channel_mappings WHERE source_id = ? AND target_id = ?", (source_id, target_id)
        )).fetchone()
        await conn.execute(sql, params)
        if saved_target and source_mode == "public_user" and not existing:
            await conn.execute(
                "INSERT INTO saved_poll_positions (owner_user_id, source_id, source_ref, last_polled_message_id) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(owner_user_id, source_id, source_ref) "
                "DO UPDATE SET last_polled_message_id = excluded.last_polled_message_id",
                (owner_id, source_id, source_ref, cursor),
            )

    await _run_in_db(action, commit=True)


async def delete_channel_mapping(source_id: int, target_id: int | None = None):
    if target_id is None:
        await _execute("DELETE FROM channel_mappings WHERE source_id = ?", (source_id,), commit=True)
        return
    await _execute(
        "DELETE FROM channel_mappings WHERE source_id = ? AND target_id = ?",
        (source_id, target_id),
        commit=True,
    )


async def has_channel_mapping(source_id: int, target_id: int) -> bool:
    row = await _fetchone(
        "SELECT 1 FROM channel_mappings WHERE source_id = ? AND target_id = ?",
        (source_id, target_id),
    )
    return row is not None


async def is_channel_mapping_enabled(source_id: int, target_id: int) -> bool:
    return await _fetchone("SELECT 1 FROM channel_mappings WHERE source_id = ? AND target_id = ? AND enabled = 1", (source_id, target_id)) is not None


async def update_channel_mapping(source_id: int, target_id: int, **changes) -> None:
    allowed = {"enabled", "realtime_sender", "realtime_fallback_to_user", "realtime_hash_perturb", "source_title", "target_title"}
    fields = [(key, value) for key, value in changes.items() if key in allowed]
    if fields:
        await _execute("UPDATE channel_mappings SET " + ", ".join(f"{key} = ?" for key, _ in fields)
                       + " WHERE source_id = ? AND target_id = ?",
                       tuple(value for _, value in fields) + (source_id, target_id), commit=True)


async def would_create_channel_mapping_cycle(source_id: int, target_id: int, *, dialog_owner=0) -> bool:
    # 图内收藏夹统一使用 -1。仅允许两个账号会话直接互转，其他环仍拒绝。
    if dialog_owner and source_id == dialog_owner:
        source_id = -1
    if source_id == target_id:
        return True
    rows = await _fetchall("SELECT source_id, target_id, dialog_owner FROM channel_mappings")
    adjacency: dict[int, set[int]] = {}
    for current_source, current_target, owner in rows:
        if owner and current_source == owner:
            current_source = -1
        if (owner and owner == dialog_owner and source_id >= -1 and target_id >= -1
                and (current_source, current_target) == (target_id, source_id)):
            continue
        adjacency.setdefault(current_source, set()).add(current_target)

    stack = [target_id]
    visited = set()
    while stack:
        current = stack.pop()
        if current == source_id:
            return True
        if current in visited:
            continue
        visited.add(current)
        stack.extend(adjacency.get(current, ()))
    return False


async def get_target_channels(source_id: int) -> list[int]:
    rows = await _fetchall("SELECT target_id FROM channel_mappings WHERE source_id = ? AND enabled = 1 ORDER BY target_id", (source_id,))
    return [row[0] for row in rows]


async def get_target_channel_mappings(source_id: int, source_mode: str | None = None) -> list[dict]:
    mode_clause = ""
    params: tuple = (source_id,)
    if source_mode:
        mode_clause = " AND source_mode = ?"
        params = (source_id, source_mode)
    rows = await _fetchall(
        "SELECT target_id, realtime_sender, realtime_fallback_to_user, realtime_hash_perturb, source_mode, source_ref, "
        "target_type "
        f"FROM channel_mappings WHERE source_id = ? AND enabled = 1{mode_clause} ORDER BY target_id",
        params,
    )
    return [
        {
            "target_id": row[0],
            "realtime_sender": row[1] or "bot",
            "realtime_fallback_to_user": bool(row[2]),
            "realtime_hash_perturb": bool(row[3]),
            "source_mode": row[4] or "bot",
            "source_ref": row[5] or "",
            "target_type": row[6] or "channel",
        }
        for row in rows
    ]


async def get_all_channel_mappings() -> list:
    return await _fetchall(
        "SELECT cm.source_id, cm.target_id, realtime_sender, realtime_fallback_to_user, realtime_hash_perturb, "
        "source_mode, cm.source_ref, CASE WHEN cm.target_id = -1 THEN COALESCE(sp.last_polled_message_id, 0) "
        "ELSE cm.last_polled_message_id END, target_type, enabled, source_title, target_title, dialog_owner "
        "FROM channel_mappings cm LEFT JOIN saved_poll_positions sp "
        "ON cm.target_id = -1 AND sp.owner_user_id = ? AND sp.source_id = cm.source_id AND sp.source_ref = cm.source_ref "
        "ORDER BY cm.target_id, cm.source_id", (get_mapping_owner_id(-1),),
    )


async def get_public_user_mapping_groups() -> list[dict]:
    owner_id = get_mapping_owner_id(-1)
    rows = await _fetchall(
        "SELECT cm.source_id, cm.source_ref, target_id, realtime_sender, realtime_fallback_to_user, "
        "realtime_hash_perturb, CASE WHEN target_id = -1 THEN COALESCE(sp.last_polled_message_id, 0) "
        "ELSE cm.last_polled_message_id END, target_type, dialog_owner "
        "FROM channel_mappings cm LEFT JOIN saved_poll_positions sp "
        "ON cm.target_id = -1 AND sp.owner_user_id = ? AND sp.source_id = cm.source_id AND sp.source_ref = cm.source_ref "
        "WHERE source_mode = 'public_user' AND cm.source_ref != '' AND enabled = 1 "
        "AND cm.dialog_owner IN (0, ?) ORDER BY cm.source_id, target_id", (owner_id, owner_id),
    )
    groups: dict[tuple[int, str, int], dict] = {}
    for row in rows:
        source_id, source_ref = row[0], row[1] or ""
        group = groups.setdefault(
            (source_id, source_ref, row[8]),
            {
                "source_id": source_id,
                "source_ref": source_ref,
                "last_polled_message_id": int(row[6] or 0),
                "mappings": [],
                **({"dialog_owner": row[8]} if row[8] else {}),
            },
        )
        group["last_polled_message_id"] = min(group["last_polled_message_id"], int(row[6] or 0))
        group["mappings"].append(
            {
                "target_id": row[2],
                "realtime_sender": row[3] or "user",
                "realtime_fallback_to_user": bool(row[4]),
                "realtime_hash_perturb": bool(row[5]),
                "source_mode": "public_user",
                "source_ref": source_ref,
                "target_type": row[7] or "channel",
                "last_polled_message_id": int(row[6] or 0),
                **({"owner_user_id": owner_id} if row[2] == -1 else {}),
            }
        )
    return list(groups.values())


async def update_public_user_poll_position(source_id: int, source_ref: str, message_id: int, target_id: int | None = None) -> None:
    owner_id = get_mapping_owner_id(-1)
    if target_id == -1:
        _require_saved_owner(owner_id)
    sql = (
        "UPDATE channel_mappings "
        "SET last_polled_message_id = CASE "
        "WHEN last_polled_message_id > ? THEN last_polled_message_id ELSE ? END "
        "WHERE source_mode = 'public_user' AND source_id = ? AND source_ref = ? AND enabled = 1 AND target_id != -1"
        + (" AND target_id = ?" if target_id is not None else "")
    )
    params = (message_id, message_id, source_id, source_ref) + ((target_id,) if target_id is not None else ())

    async def action(conn: aiosqlite.Connection):
        if target_id is None:
            saved_rule = await (await conn.execute(
                "SELECT 1 FROM channel_mappings WHERE source_mode = 'public_user' AND source_id = ? "
                "AND source_ref = ? AND enabled = 1 AND target_id = -1", (source_id, source_ref)
            )).fetchone()
            if saved_rule:
                _require_saved_owner(owner_id)
        if target_id != -1:
            await conn.execute(sql, params)
        if target_id in (None, -1) and owner_id > 0:
            await conn.execute(
                "INSERT INTO saved_poll_positions (owner_user_id, source_id, source_ref, last_polled_message_id) "
                "SELECT ?, source_id, source_ref, ? FROM channel_mappings WHERE source_id = ? AND source_ref = ? "
                "AND target_id = -1 AND source_mode = 'public_user' AND enabled = 1 "
                "ON CONFLICT(owner_user_id, source_id, source_ref) DO UPDATE SET "
                "last_polled_message_id = MAX(saved_poll_positions.last_polled_message_id, excluded.last_polled_message_id)",
                (owner_id, max(0, int(message_id)), source_id, source_ref),
            )

    await _run_in_db(action, commit=True)
