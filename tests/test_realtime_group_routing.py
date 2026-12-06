"""用真实 Telegram 更新模型验证群消息入口，避免仅直接调用处理函数。"""
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.types import Update

from sync_worker.realtime import bot_events
from telegram_runtime import state


class RealtimeGroupRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = Bot("123456:offline-test-token")

    async def asyncTearDown(self):
        await self.bot.session.close()

    async def dispatch(self, chat_type, edited=False):
        event = "edited_message" if edited else "message"
        update = Update.model_validate({
            "update_id": 1,
            event: {
                "message_id": 10, "date": 1700000000, "text": "test",
                "chat": {"id": -123 if chat_type != "private" else 123, "type": chat_type},
                "from": {"id": 321, "is_bot": False, "first_name": "Test"},
            },
        })
        await state.dp.feed_update(self.bot, update)

    async def test_group_messages_sync_but_private_messages_only_log(self):
        for chat_type in ("group", "supergroup", "private"):
            with self.subTest(chat_type=chat_type), patch.object(
                bot_events, "handle_new_post", AsyncMock()
            ) as sync, patch.object(bot_events, "debug_log_bot_message", AsyncMock()) as debug:
                await self.dispatch(chat_type)
                debug.assert_awaited_once()
                if chat_type == "private":
                    sync.assert_not_awaited()
                else:
                    sync.assert_awaited_once()
                    self.assertEqual(sync.await_args.args[0].chat.type, chat_type)

    async def test_group_edits_sync_but_private_edits_do_not(self):
        for chat_type in ("group", "supergroup", "private"):
            with self.subTest(chat_type=chat_type), patch.object(
                bot_events, "handle_edited_post", AsyncMock()
            ) as sync:
                await self.dispatch(chat_type, edited=True)
                if chat_type == "private":
                    sync.assert_not_awaited()
                else:
                    sync.assert_awaited_once()
