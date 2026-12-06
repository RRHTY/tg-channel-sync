"""SQLite 连接与串行事务入口；提交、回滚及事件循环切换语义集中在此。"""
from __future__ import annotations
import asyncio
from collections.abc import Awaitable
from collections.abc import Callable
import aiosqlite
from app_paths import ensure_runtime_dirs
from storage import state


async def _ensure_db_context() -> asyncio.Lock:

    current_loop = asyncio.get_running_loop()
    if state._db_lock is None:
        state._db_lock = asyncio.Lock()
        state._db_loop = current_loop
        return state._db_lock
    if state._db_loop is not current_loop:
        state._compiled_filter_rules = None
        old_conn = state._db_conn
        state._db_conn = None
        state._db_lock = asyncio.Lock()
        state._db_loop = current_loop
        if old_conn is not None:
            await old_conn.close()
    return state._db_lock


async def _configure_connection(conn: aiosqlite.Connection) -> aiosqlite.Connection:
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA busy_timeout=5000")
    await conn.execute("PRAGMA synchronous=NORMAL")
    return conn


async def _get_connection() -> aiosqlite.Connection:

    ensure_runtime_dirs()
    async with await _ensure_db_context():
        if state._db_conn is None:
            state._db_conn = await aiosqlite.connect(state.DB_FILE)
            await _configure_connection(state._db_conn)
    return state._db_conn


async def close_db() -> None:

    async with await _ensure_db_context():
        state._compiled_filter_rules = None
        if state._db_conn is not None:
            await state._db_conn.close()
            state._db_conn = None


async def _run_in_db(
    action: Callable[[aiosqlite.Connection], Awaitable[None | object]],
    *,
    commit: bool = False,
):
    conn = await _get_connection()
    async with await _ensure_db_context():
        try:
            result = await action(conn)
            if commit:
                await conn.commit()
            return result
        except BaseException:
            if commit:
                await conn.rollback()
            raise


async def _fetchall(sql: str, params: tuple = ()) -> list:
    async def action(conn: aiosqlite.Connection):
        cursor = await conn.execute(sql, params)
        return await cursor.fetchall()

    return await _run_in_db(action)


async def _fetchone(sql: str, params: tuple = ()):
    async def action(conn: aiosqlite.Connection):
        cursor = await conn.execute(sql, params)
        return await cursor.fetchone()

    return await _run_in_db(action)


async def _execute(sql: str, params: tuple = (), *, commit: bool = False):
    async def action(conn: aiosqlite.Connection):
        await conn.execute(sql, params)

    return await _run_in_db(action, commit=commit)


async def _executemany(sql: str, rows: list[tuple], *, commit: bool = False):
    async def action(conn: aiosqlite.Connection):
        await conn.executemany(sql, rows)

    return await _run_in_db(action, commit=commit)
