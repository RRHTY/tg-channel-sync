"""Bot 客户端生命周期、上传限流窗口与轮换选择。"""
import asyncio
import logging
import time
from math import ceil
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
import database as db
from app_config import get_config
from telegram_runtime import state
from telegram_runtime.config import (
    _telegram_config,
    build_proxy_url,
    has_local_bot_api_server,
)


def _build_bot_client(bot_token: str, *, use_local_api: bool = False):
    session_kwargs = {"timeout": 3600, "proxy": build_proxy_url()}
    if use_local_api and _telegram_config().get("bot_api_base_url"):
        session_kwargs["api"] = TelegramAPIServer.from_base(_telegram_config()["bot_api_base_url"])
    session = AiohttpSession(**session_kwargs)
    return Bot(token=bot_token, session=session)


def _build_upload_bot_pool(primary_bot, primary_token: str, *, use_local_api: bool):
    telegram = _telegram_config()
    seen_tokens = set()
    pool = []

    def add_bot(client, token: str, label: str):
        clean_token = str(token or "").strip()
        if not clean_token or clean_token in seen_tokens:
            return
        seen_tokens.add(clean_token)
        pool.append(
            {
                "client": client,
                "token": clean_token,
                "label": label,
                "window_started_at": 0.0,
                "uploaded_bytes": 0,
                "cooldown_until": 0.0,
                "disabled": False,
                "disabled_reason": "",
            }
        )

    if primary_bot is not None:
        add_bot(primary_bot, primary_token, "主 Bot")

    for index, token in enumerate(telegram.get("extra_bot_tokens", []), start=2):
        try:
            add_bot(_build_bot_client(str(token).strip(), use_local_api=use_local_api), token, f"Bot#{index}")
        except Exception as exc:
            logging.warning("Init extra bot failed for Bot#%s: %s", index, exc)

    return pool


def init_bot_client(*, use_local_api: bool | None = None):

    telegram = _telegram_config()
    bot_token = telegram.get("bot_token", "").strip()
    if not bot_token:
        state.aiogram_bot = None
        state.upload_bots = []
        return None

    if use_local_api is None:
        use_local_api = has_local_bot_api_server()
    state.aiogram_bot = _build_bot_client(bot_token, use_local_api=use_local_api)
    state.upload_bots = _build_upload_bot_pool(state.aiogram_bot, bot_token, use_local_api=use_local_api)
    state.upload_bot_rr_index = 0
    state.bot_api_mode = "local" if use_local_api else "cloud"
    return state.aiogram_bot


async def close_bot_client():

    closed_clients = set()
    for item in state.upload_bots:
        client = item["client"]
        if client is not None and id(client) not in closed_clients:
            closed_clients.add(id(client))
            try:
                await client.session.close()
            except Exception:
                pass
    if state.aiogram_bot is not None and id(state.aiogram_bot) not in closed_clients:
        try:
            await state.aiogram_bot.session.close()
        except Exception:
            pass
    state.aiogram_bot = None
    state.upload_bots = []
    state.upload_bot_rr_index = 0
    state.bot_api_mode = "cloud"


def get_upload_bot_count():
    return len(state.upload_bots) or (1 if state.aiogram_bot is not None else 0)


def is_bot_client(client) -> bool:
    if client is None:
        return False
    if state.aiogram_bot is not None and client == state.aiogram_bot:
        return True
    return any(item["client"] == client for item in state.upload_bots)


def is_using_local_bot_api() -> bool:
    return state.bot_api_mode == "local" and has_local_bot_api_server()


def should_upload_via_bot(file_size: int) -> bool:
    if state.aiogram_bot is None:
        return False
    if is_using_local_bot_api():
        return True
    max_mb = float(get_config()["sync"].get("bot_upload_max_mb", 50) or 50)
    return file_size <= max_mb * 1024 * 1024


def _reset_window_if_needed(bot_state: dict, now: float, window_seconds: float):
    if bot_state["window_started_at"] <= 0:
        bot_state["window_started_at"] = now
        bot_state["uploaded_bytes"] = 0
        return
    if now - bot_state["window_started_at"] >= window_seconds:
        bot_state["window_started_at"] = now
        bot_state["uploaded_bytes"] = 0


def _window_reset_at(bot_state: dict, window_seconds: float) -> float:
    started_at = float(bot_state.get("window_started_at", 0.0) or 0.0)
    if started_at <= 0:
        return 0.0
    return started_at + window_seconds


def parse_retry_after_seconds(exc: Exception) -> int | None:
    match = state.RETRY_AFTER_RE.search(str(exc or ""))
    if not match:
        return None
    try:
        return int(match.group("seconds"))
    except (TypeError, ValueError):
        return None


def should_disable_upload_bot_for_error(exc: Exception) -> bool:
    text = str(exc or "").lower()
    return any(
        pattern in text
        for pattern in (
            "unauthorized",
            "invalid token",
            "bot token is invalid",
            "token is invalid",
        )
    )


def describe_upload_bot(client, fallback: str = "Bot") -> str:
    for bot_state in state.upload_bots:
        if bot_state["client"] == client:
            return bot_state["label"]
    if state.aiogram_bot is not None and client == state.aiogram_bot:
        return "主 Bot"
    return fallback


async def acquire_upload_bot(file_size: int, wait_if_unavailable: bool = True):

    if not state.upload_bots:
        if state.aiogram_bot is None:
            raise RuntimeError("Bot 未配置或未连接，无法执行 Bot 上传")
        return {"client": state.aiogram_bot, "label": "主 Bot"}

    sync_cfg = get_config()["sync"]
    rate_limit_enabled = bool(sync_cfg.get("bot_rate_limit_enabled", False))
    threshold_bytes = int(float(sync_cfg.get("bot_rate_limit_gb", 10) or 10) * 1024 * 1024 * 1024)
    window_seconds = float(sync_cfg.get("bot_rate_limit_window_hours", 24) or 24) * 3600

    while True:
        now = time.time()
        earliest_ready_at = None
        total = len(state.upload_bots)
        disabled_count = 0
        blocked_labels = []

        for offset in range(total):
            idx = (state.upload_bot_rr_index + offset) % total
            bot_state = state.upload_bots[idx]
            if bot_state.get("disabled"):
                disabled_count += 1
                continue
            if rate_limit_enabled:
                _reset_window_if_needed(bot_state, now, window_seconds)
            if bot_state["cooldown_until"] > now:
                earliest_ready_at = bot_state["cooldown_until"] if earliest_ready_at is None else min(earliest_ready_at, bot_state["cooldown_until"])
                blocked_labels.append(f"{bot_state['label']}({max(1, int(bot_state['cooldown_until'] - now))}秒)")
                continue
            if rate_limit_enabled and threshold_bytes > 0 and bot_state["uploaded_bytes"] >= threshold_bytes:
                blocked_until = max(bot_state["cooldown_until"], _window_reset_at(bot_state, window_seconds))
                earliest_ready_at = blocked_until if earliest_ready_at is None else min(earliest_ready_at, blocked_until)
                blocked_labels.append(f"{bot_state['label']}({max(1, int(blocked_until - now))}秒)")
                continue
            state.upload_bot_rr_index = (idx + 1) % total
            return {"client": bot_state["client"], "label": bot_state["label"]}

        if disabled_count == total:
            raise RuntimeError("全部上传 Bot 均已失效，请检查 BOT_TOKEN / 额外 BOT_TOKEN 配置")
        if not wait_if_unavailable:
            return None
        wait_seconds = max(1, int((earliest_ready_at or (now + 5)) - now))
        detail = f"：{'、'.join(blocked_labels)}" if blocked_labels else ""
        await db.add_msg_log("BOT_WAIT", f"Bot 上传池暂时不可用{detail}，等待 {wait_seconds} 秒后继续；如需立即继续，可切换为辅助账号发送")
        from sync_worker.runtime import sync_state
        from sync_worker.runtime.flood_wait import wait_countdown
        await wait_countdown(wait_seconds, "重试 Bot 上传", sync_state)


async def note_upload_success(bot_client, file_size: int):
    if not state.upload_bots:
        return
    now = time.time()
    sync_cfg = get_config()["sync"]
    rate_limit_enabled = bool(sync_cfg.get("bot_rate_limit_enabled", False))
    threshold_bytes = int(float(sync_cfg.get("bot_rate_limit_gb", 10) or 10) * 1024 * 1024 * 1024)
    window_seconds = float(sync_cfg.get("bot_rate_limit_window_hours", 24) or 24) * 3600
    cooldown_seconds = float(sync_cfg.get("bot_rate_limit_cooldown_minutes", 300) or 300) * 60
    for bot_state in state.upload_bots:
        if bot_state["client"] == bot_client:
            _reset_window_if_needed(bot_state, now, window_seconds)
            previous_bytes = max(0, int(bot_state.get("uploaded_bytes", 0) or 0))
            bot_state["uploaded_bytes"] += max(0, int(file_size))
            if rate_limit_enabled and threshold_bytes > 0 and previous_bytes < threshold_bytes <= bot_state["uploaded_bytes"]:
                lock_until = max(now + cooldown_seconds, _window_reset_at(bot_state, window_seconds))
                bot_state["cooldown_until"] = max(float(bot_state.get("cooldown_until", 0.0) or 0.0), lock_until)
                wait_minutes = max(1, ceil(max(0.0, lock_until - now) / 60))
                await db.add_msg_log("BOT_ROTATE", f"{bot_state['label']} 达到上传阈值，暂停 {wait_minutes} 分钟并轮换下一个 Bot")
            break


async def mark_upload_bot_cooldown(bot_client, cooldown_seconds: int, reason: str = ""):
    if not state.upload_bots or bot_client is None:
        return None
    now = time.time()
    wait_seconds = max(1, int(cooldown_seconds or 0))
    for bot_state in state.upload_bots:
        if bot_state["client"] != bot_client:
            continue
        bot_state["cooldown_until"] = max(float(bot_state.get("cooldown_until", 0.0) or 0.0), now + wait_seconds)
        detail = f" | {reason}" if reason else ""
        await db.add_msg_log("BOT_ROTATE", f"{bot_state['label']} 遇到频控，冷却 {wait_seconds} 秒并轮换下一个 Bot{detail}")
        return bot_state["label"]
    return None


async def disable_upload_bot(bot_client, reason: str = ""):
    if not state.upload_bots or bot_client is None:
        return None
    detail = str(reason or "").strip()
    for bot_state in state.upload_bots:
        if bot_state["client"] != bot_client:
            continue
        if bot_state.get("disabled"):
            return bot_state["label"]
        bot_state["disabled"] = True
        bot_state["disabled_reason"] = detail
        suffix = f" | {detail}" if detail else ""
        await db.add_msg_log("BOT_DISABLE", f"{bot_state['label']} 因认证异常已退出轮换池{suffix}")
        return bot_state["label"]
    return None
