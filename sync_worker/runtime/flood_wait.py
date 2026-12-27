"""Telegram 明确拒绝发送时，只暂停当前投递，按服务端指定的秒数重试。"""
import asyncio
from math import ceil
from time import monotonic

import database as db


async def wait_for_flood(seconds: int, msg_id: int, state: dict) -> None:
    await wait_countdown(seconds, f"重试消息 {msg_id}", state, log=True)


async def wait_countdown(seconds, action, state, *, log=False):
    deadline = monotonic() + seconds
    previous = state["current_text"]
    if log:
        await db.add_log("WARNING", f"Telegram 发送限速，等待 {seconds} 秒后{action}")
    visible = state["is_syncing"]
    if visible:
        state["waiting"] = True
    try:
        while not state["stop_requested"]:
            if visible and state.get("pause_requested"):
                from .control import checkpoint
                await checkpoint()
            remaining = deadline - monotonic()
            if remaining <= 0:
                return
            if visible:
                state["current_text"] = f"Telegram 发送限速，{ceil(remaining)} 秒后{action}"
            await asyncio.sleep(min(1, remaining))
        raise asyncio.CancelledError
    finally:
        if visible:
            state["waiting"] = False
            state["current_text"] = previous
