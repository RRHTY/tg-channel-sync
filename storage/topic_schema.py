"""在 init_db 的事务内升级旧唯一键。大量普通消息映射保留原表，话题副本单独按目标索引。"""

# 新库直接使用最终表结构。老库升级时，缺失的非必填字段由同一份定义提供默认值。
_DEFS = {
    "channel_mappings": """
        id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL, target_id INTEGER NOT NULL,
        realtime_sender TEXT NOT NULL DEFAULT 'bot', realtime_fallback_to_user INTEGER NOT NULL DEFAULT 1,
        realtime_hash_perturb INTEGER NOT NULL DEFAULT 0, source_mode TEXT NOT NULL DEFAULT 'bot',
        source_ref TEXT NOT NULL DEFAULT '', last_polled_message_id INTEGER NOT NULL DEFAULT 0,
        target_type TEXT NOT NULL DEFAULT 'channel', dialog_owner INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1, source_title TEXT NOT NULL DEFAULT '', target_title TEXT NOT NULL DEFAULT '',
        source_topic_id INTEGER NOT NULL DEFAULT 0, target_topic_id INTEGER NOT NULL DEFAULT 0,
        source_topic_title TEXT NOT NULL DEFAULT '', target_topic_title TEXT NOT NULL DEFAULT '',
        UNIQUE(source_id, target_id, source_topic_id, target_topic_id)""",
    "saved_poll_positions": """
        owner_user_id INTEGER NOT NULL CHECK(owner_user_id > 0), source_id INTEGER NOT NULL, source_ref TEXT NOT NULL,
        last_polled_message_id INTEGER NOT NULL DEFAULT 0, source_topic_id INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(owner_user_id, source_id, source_ref, source_topic_id)""",
    "message_sync_receipts": """
        source_channel_id INTEGER NOT NULL, source_msg_id INTEGER NOT NULL, target_channel_id INTEGER NOT NULL,
        owner_user_id INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL CHECK(status IN ('sending', 'unconfirmed')),
        reason TEXT NOT NULL DEFAULT '', updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        source_topic_id INTEGER NOT NULL DEFAULT 0, target_topic_id INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(source_channel_id, source_msg_id, target_channel_id, owner_user_id, target_topic_id)""",
    "history_failures": """
        source_channel_id INTEGER NOT NULL, target_channel_id INTEGER NOT NULL, owner_user_id INTEGER NOT NULL,
        source_msg_id INTEGER NOT NULL, mode TEXT NOT NULL, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        reason TEXT NOT NULL DEFAULT '', params TEXT NOT NULL DEFAULT '',
        source_topic_id INTEGER NOT NULL DEFAULT 0, target_topic_id INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(source_channel_id,target_channel_id,owner_user_id,source_topic_id,target_topic_id,source_msg_id)""",
}


async def ensure_topic_table(conn, table: str):
    definition = _DEFS[table]
    fields = await (await conn.execute(f"PRAGMA table_info({table})")).fetchall()
    if not fields:
        await conn.execute(f"CREATE TABLE {table} ({definition})")
        return
    names = [row[1] for row in fields]
    if "source_topic_id" in names:
        return
    # SQLite 无法直接改变唯一约束。保留旧列（含规则 ID 和原断点），出错则由 init_db 整体回滚。
    columns = ", ".join('"' + name.replace('"', '""') + '"' for name in names)
    await conn.execute(f"CREATE TABLE {table}_upgrade ({definition})")
    await conn.execute(f"INSERT INTO {table}_upgrade ({columns}) SELECT {columns} FROM {table}")
    await conn.execute(f"DROP TABLE {table}")
    await conn.execute(f"ALTER TABLE {table}_upgrade RENAME TO {table}")


async def migrate_topic_deliveries(conn):
    for table in ("saved_poll_positions", "message_sync_receipts", "history_failures"):
        await ensure_topic_table(conn, table)

    await conn.execute("""
        CREATE TABLE IF NOT EXISTS topic_message_mappings (
            source_channel_id INTEGER NOT NULL, source_msg_id INTEGER NOT NULL, target_channel_id INTEGER NOT NULL,
            owner_user_id INTEGER NOT NULL, target_topic_id INTEGER NOT NULL CHECK(target_topic_id > 1),
            target_msg_id INTEGER NOT NULL, sender_identity TEXT,
            PRIMARY KEY(source_channel_id,source_msg_id,target_channel_id,owner_user_id,target_topic_id)
        )
    """)
