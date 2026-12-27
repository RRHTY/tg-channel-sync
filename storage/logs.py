"""系统/消息日志的读写、保留上限与终端输出。"""
from __future__ import annotations
import logging
import aiosqlite
from app_config import get_config
from storage.state import LOG_RETENTION_LIMIT
from storage.connection import (
    _run_in_db,
    _fetchall,
    _execute,
)


async def _append_log(table: str, fields: tuple[str, str], values: tuple[str, str]) -> None:
    columns = ", ".join(fields)
    placeholders = ", ".join("?" for _ in fields)
    retention_limit = get_log_retention_limit(table)

    async def action(conn: aiosqlite.Connection):
        cursor = await conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", values)
        # 每 64 条清理一次尾部，导出和首页仍严格按设置读取。
        if cursor.lastrowid % 64 and getattr(conn, table + "_limit", None) == retention_limit:
            return
        setattr(conn, table + "_limit", retention_limit)
        await conn.execute(
            f"DELETE FROM {table} WHERE id < (SELECT id FROM {table} ORDER BY id DESC LIMIT 1 OFFSET ? - 1)",
            (retention_limit,),
        )

    await _run_in_db(action, commit=True)
    _emit_terminal_log(table, values)


def _debug_terminal_logs_enabled() -> bool:
    return bool(get_config().get("app", {}).get("debug_terminal_logs", False))


def _terminal_log_level(label: str) -> int:
    text = str(label or "").upper()
    if "ERROR" in text or "FAIL" in text:
        return logging.ERROR
    if "WARN" in text or "DROP" in text:
        return logging.WARNING
    return logging.INFO


def _emit_terminal_log(table: str, values: tuple[str, str]) -> None:
    if not _debug_terminal_logs_enabled():
        return
    kind = "SYS" if table == "system_logs" else "MSG" if table == "message_logs" else table
    label, detail = values
    logging.getLogger("tg-channel-sync").log(_terminal_log_level(label), "[%s][%s] %s", kind, label, detail)


def get_log_retention_limit(table: str) -> int:
    sync_cfg = get_config().get("sync", {})
    if table == "system_logs":
        value = sync_cfg.get("system_log_retention_limit", 1000)
        default_value = 1000
    elif table == "message_logs":
        value = sync_cfg.get("message_log_retention_limit", 5000)
        default_value = 5000
    else:
        value = LOG_RETENTION_LIMIT
        default_value = LOG_RETENTION_LIMIT
    try:
        return max(100, int(value or default_value))
    except (TypeError, ValueError):
        return default_value


async def add_log(level: str, message: str):
    await _append_log("system_logs", ("level", "message"), (level, message))


async def add_sys_log(level: str, message: str):
    await add_log(level, message)


async def add_msg_log(action: str, detail: str):
    await _append_log("message_logs", ("action", "detail"), (action, detail))


async def get_sys_logs_after(last_id: int) -> list:
    return await _fetchall(
        "SELECT id, datetime(created_at, 'localtime'), level, message "
        "FROM system_logs WHERE id > ? ORDER BY id ASC LIMIT 50",
        (last_id,),
    )


async def get_recent_sys_logs(limit: int = LOG_RETENTION_LIMIT) -> list:
    return await _fetchall(
        "SELECT id, datetime(created_at, 'localtime'), level, message "
        "FROM system_logs ORDER BY id DESC LIMIT ?",
        (limit,),
    )


async def get_msg_logs_after(last_id: int) -> list:
    return await _fetchall(
        "SELECT id, datetime(created_at, 'localtime'), action, detail "
        "FROM message_logs WHERE id > ? ORDER BY id ASC LIMIT 50",
        (last_id,),
    )


async def get_recent_msg_logs(limit: int = LOG_RETENTION_LIMIT) -> list:
    return await _fetchall(
        "SELECT id, datetime(created_at, 'localtime'), action, detail "
        "FROM message_logs ORDER BY id DESC LIMIT ?",
        (limit,),
    )


async def get_all_sys_logs() -> list:
    return list(reversed(await get_recent_sys_logs(get_log_retention_limit("system_logs"))))


async def get_all_msg_logs() -> list:
    return list(reversed(await get_recent_msg_logs(get_log_retention_limit("message_logs"))))


async def clear_sys_logs():
    await _execute("DELETE FROM system_logs", commit=True)


async def clear_msg_logs():
    await _execute("DELETE FROM message_logs", commit=True)
