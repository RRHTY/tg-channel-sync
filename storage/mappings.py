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
    source_topic_id: int = 0,
    target_topic_id: int = 0,
    source_topic_title: str = "",
    target_topic_title: str = "",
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
        "source_mode, source_ref, last_polled_message_id, target_type, dialog_owner, "
        "source_topic_id, target_topic_id, source_topic_title, target_topic_title) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(source_id, target_id, source_topic_id, target_topic_id) DO UPDATE SET "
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
        source_topic_id, target_topic_id, source_topic_title, target_topic_title,
    )

    async def action(conn: aiosqlite.Connection):
        existing = await (await conn.execute(
            "SELECT 1 FROM channel_mappings WHERE source_id=? AND target_id=? AND source_topic_id=? AND target_topic_id=?",
            (source_id, target_id, source_topic_id, target_topic_id)
        )).fetchone()
        await conn.execute(sql, params)
        if saved_target and source_mode == "public_user" and not existing:
            await conn.execute(
                "INSERT INTO saved_poll_positions (owner_user_id, source_id, source_ref, last_polled_message_id, source_topic_id) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(owner_user_id, source_id, source_ref, source_topic_id) "
                "DO UPDATE SET last_polled_message_id = excluded.last_polled_message_id",
                (owner_id, source_id, source_ref, cursor, source_topic_id),
            )

        if source_topic_id or target_topic_id:
            row = await (await conn.execute(
                "SELECT id FROM channel_mappings WHERE source_id=? AND target_id=? AND source_topic_id=? AND target_topic_id=?",
                (source_id, target_id, source_topic_id, target_topic_id))).fetchone()
            return row[0]

    return await _run_in_db(action, commit=True)


def _rule_key(source_id, target_id, rule_id):
    # 兼容旧客户端按会话对操作，绝不能误改同一会话对下的其他话题。
    where = "source_id=? AND target_id=?"
    if rule_id is None:
        return where + " AND source_topic_id=0 AND target_topic_id=0", (source_id, target_id)
    return where + " AND id=? AND dialog_owner IN (0,?)", (source_id, target_id, rule_id, get_mapping_owner_id(-1))


async def delete_channel_mapping(source_id: int, target_id: int | None = None, *, rule_id=None):
    if target_id is None:
        await _execute("DELETE FROM channel_mappings WHERE source_id=? AND source_topic_id=0 AND target_topic_id=0",
                       (source_id,), commit=True)
        return
    where, params = _rule_key(source_id, target_id, rule_id)
    await _execute("DELETE FROM channel_mappings WHERE " + where, params, commit=True)


async def has_channel_mapping(source_id: int, target_id: int, *, source_topic_id=0, target_topic_id=0, exclude_id=None):
    # 同一目的地不能同时匹配“所有话题”和一个具体来源话题。旧默认目标与主话题等价。
    return await _fetchone(
        "SELECT 1 FROM channel_mappings WHERE source_id=? AND target_id=? "
        "AND (source_topic_id=0 OR ?=0 OR source_topic_id=?) "
        "AND (target_topic_id=? OR (target_topic_id<=1 AND ?<=1)) AND id!=?",
        (source_id, target_id, source_topic_id, source_topic_id, target_topic_id, target_topic_id, exclude_id or 0),
    ) is not None


async def is_channel_mapping_enabled(source_id: int, target_id: int, *, rule_id=None,
                                     source_topic_id=0, target_topic_id=0) -> bool:
    where, params = _rule_key(source_id, target_id, rule_id)
    if rule_id is not None:
        where += " AND source_topic_id=? AND target_topic_id=?"
        params += (source_topic_id, target_topic_id)
    return await _fetchone("SELECT 1 FROM channel_mappings WHERE enabled=1 AND " + where, params) is not None


async def update_channel_mapping(source_id: int, target_id: int, *, rule_id=None, topics=None,
                                 new_cursor=None, **changes) -> None:
    allowed = {"enabled", "realtime_sender", "realtime_fallback_to_user", "realtime_hash_perturb",
               "source_title", "target_title", "source_topic_title", "target_topic_title"}
    fields = {key: value for key, value in changes.items() if key in allowed}
    if topics is not None:
        fields.update(source_topic_id=topics.source, target_topic_id=topics.target)
    if new_cursor is not None and target_id != -1:
        fields["last_polled_message_id"] = new_cursor
    if not fields:
        return
    where, params = _rule_key(source_id, target_id, rule_id)
    assignments = ", ".join(f"{key}=?" for key in fields)

    async def action(conn):
        result = await conn.execute(f"UPDATE channel_mappings SET {assignments} WHERE {where}", (*fields.values(), *params))
        if rule_id and not result.rowcount:
            raise ValueError("映射不存在，请刷新列表")
        if new_cursor is not None and target_id == -1:
            # 只更新当前登录账号。旧话题和其他账号的轮询位置继续隔离保存。
            owner = _require_saved_owner(get_mapping_owner_id(-1))
            await conn.execute(
                "INSERT INTO saved_poll_positions(owner_user_id,source_id,source_ref,last_polled_message_id,source_topic_id) "
                "SELECT ?,source_id,source_ref,?,source_topic_id FROM channel_mappings WHERE id=? "
                "ON CONFLICT(owner_user_id, source_id, source_ref, source_topic_id) "
                "DO UPDATE SET last_polled_message_id=excluded.last_polled_message_id",
                (owner, new_cursor, rule_id))

    await _run_in_db(action, commit=True)


async def would_create_channel_mapping_cycle(source_id: int, target_id: int, *, dialog_owner=0,
                                             source_topic_id=0, target_topic_id=0, exclude_id=None) -> bool:
    # 图的节点是实际接收位置。来源 0 是通配符，接收 0 在论坛中等价于主话题。
    if dialog_owner and source_id == dialog_owner:
        source_id = -1
    rows = await _fetchall("SELECT source_id, target_id, dialog_owner, source_topic_id, target_topic_id "
                           "FROM channel_mappings WHERE id!=?", (exclude_id or 0,))
    adjacency = {}
    for src, tgt, owner, source_topic, target_topic in rows:
        if owner and src == owner:
            src = -1
        if (owner and owner == dialog_owner and source_id >= -1 and target_id >= -1
                and (src, tgt) == (target_id, source_id)):
            continue
        adjacency.setdefault(src, []).append((source_topic, tgt, target_topic or 1))

    stack = [(target_id, target_topic_id or 1)]
    visited = set()
    while stack:
        chat, topic = stack.pop()
        if chat == source_id and source_topic_id in (0, topic):
            return True
        if (chat, topic) in visited:
            continue
        visited.add((chat, topic))
        stack.extend((tgt, dest) for src_topic, tgt, dest in adjacency.get(chat, ()) if src_topic in (0, topic))
    return False


def _topic_fields(rule_id, source, target):
    if not (source or target):
        return {}
    return {"rule_id": rule_id, "source_topic_id": source, "target_topic_id": target}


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
        "target_type, id, source_topic_id, target_topic_id "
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
            **_topic_fields(*row[7:10]),
        }
        for row in rows
    ]


async def get_all_channel_mappings() -> list:
    return await _fetchall(
        "SELECT cm.source_id, cm.target_id, realtime_sender, realtime_fallback_to_user, realtime_hash_perturb, "
        "source_mode, cm.source_ref, CASE WHEN cm.target_id = -1 THEN COALESCE(sp.last_polled_message_id, 0) "
        "ELSE cm.last_polled_message_id END, target_type, enabled, source_title, target_title, dialog_owner, "
        "cm.id, cm.source_topic_id, cm.target_topic_id, source_topic_title, target_topic_title "
        "FROM channel_mappings cm LEFT JOIN saved_poll_positions sp "
        "ON cm.target_id = -1 AND sp.owner_user_id = ? AND sp.source_id = cm.source_id AND sp.source_ref = cm.source_ref AND sp.source_topic_id=cm.source_topic_id "
        "ORDER BY cm.target_id, cm.source_id", (get_mapping_owner_id(-1),),
    )


async def get_public_user_mapping_groups() -> list[dict]:
    owner_id = get_mapping_owner_id(-1)
    rows = await _fetchall(
        "SELECT cm.source_id, cm.source_ref, target_id, realtime_sender, realtime_fallback_to_user, "
        "realtime_hash_perturb, CASE WHEN target_id = -1 THEN COALESCE(sp.last_polled_message_id, 0) "
        "ELSE cm.last_polled_message_id END, target_type, dialog_owner, cm.id, cm.source_topic_id, cm.target_topic_id "
        "FROM channel_mappings cm LEFT JOIN saved_poll_positions sp "
        "ON cm.target_id = -1 AND sp.owner_user_id = ? AND sp.source_id = cm.source_id AND sp.source_ref = cm.source_ref AND sp.source_topic_id=cm.source_topic_id "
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
                **_topic_fields(*row[9:12]),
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
    result = []
    for group in groups.values():
        mappings = group["mappings"]
        if len(mappings) < 2 or not any(m.get("rule_id") for m in mappings):
            result.append(group)
            continue
        # 单条规则可能长期卡在一个失败 ID。只按最小断点翻页会让其余规则永远看不到下一页。
        by_cursor = {}
        for mapping in mappings:
            by_cursor.setdefault(mapping["last_polled_message_id"], []).append(mapping)
        for cursor, targets in by_cursor.items():
            result.append({**group, "last_polled_message_id": cursor, "mappings": targets})
    return result


async def update_public_user_poll_position(source_id: int, source_ref: str, message_id: int, target_id: int | None = None, *, rule_id=None,
                                           source_topic_id=0, target_topic_id=0) -> None:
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

    # 按规则推进，不让同一群的其他话题共享断点。
    if rule_id is not None:
        sql += " AND id=? AND source_topic_id=? AND target_topic_id=?"
        params += (rule_id, source_topic_id, target_topic_id)
    else:
        sql += " AND source_topic_id=0 AND target_topic_id=0"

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
                "INSERT INTO saved_poll_positions (owner_user_id, source_id, source_ref, last_polled_message_id, source_topic_id) "
                "SELECT ?, source_id, source_ref, ?, source_topic_id FROM channel_mappings WHERE source_id = ? AND source_ref = ? "
                "AND target_id = -1 AND source_mode = 'public_user' AND enabled = 1 "
                "AND ((? IS NULL AND source_topic_id=0) OR (id=? AND source_topic_id=?)) "
                "ON CONFLICT(owner_user_id, source_id, source_ref, source_topic_id) DO UPDATE SET "
                "last_polled_message_id = MAX(saved_poll_positions.last_polled_message_id, excluded.last_polled_message_id)",
                (owner_id, max(0, int(message_id)), source_id, source_ref, rule_id, rule_id, source_topic_id),
            )

    await _run_in_db(action, commit=True)
