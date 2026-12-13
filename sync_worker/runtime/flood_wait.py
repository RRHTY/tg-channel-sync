"""Telegram 明确拒绝发送时，只暂停当前投递，按服务端指定的秒数重试。"""
import asyncio
from math import ceil
from time import monotonic

import database as db


async def wait_for_flood(seconds: int, msg_id: int, state: dict) -> None:
    deadline = monotonic() + seconds
    previous = state["current_text"]
    await db.add_log("WARNING", f"Telegram 发送限速，等待 {seconds} 秒后重试消息 {msg_id}")
    try:
        while not state["stop_requested"]:
            remaining = deadline - monotonic()
            if remaining <= 0:
                return
            if state["is_syncing"]:
                state["current_text"] = f"Telegram 发送限速，{ceil(remaining)} 秒后重试消息 {msg_id}"
            await asyncio.sleep(min(1, remaining))
        raise asyncio.CancelledError
    finally:
        if state["is_syncing"]:
            state["current_text"] = previous
