"""真实 Bot API Message 的回复位于嵌套对象中，单条与相册均须传给目标映射。"""
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.methods import CopyMessage, SendMessage
from aiogram.types import Message
from services.message_senders import SentResult

from sync_worker.core.media import get_reply_source_msg_id
from sync_worker.realtime import bot_events
from telegram_runtime import state


def message(message_id=12, album=False):
    payload = {
        "message_id": message_id, "date": 1700000000,
        "chat": {"id": -10010, "type": "channel", "title": "Source"},
        "reply_to_message": {
            "message_id": 11, "date": 1700000000, "text": "original",
            "chat": {"id": -10010, "type": "channel"},
        },
    }
    if album:
        payload.update(media_group_id="album", caption="reply", photo=[{
            "file_id": "photo", "file_unique_id": "unique", "width": 10, "height": 10,
        }])
    else:
        payload["text"] = "reply"
    return Message.model_validate(payload)


class RealtimeReplyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.bot = SimpleNamespace(
            copy_message=AsyncMock(return_value=SimpleNamespace(message_id=30)),
            copy_messages=AsyncMock(return_value=[SimpleNamespace(message_id=30), SimpleNamespace(message_id=31)]),
            send_media_group=AsyncMock(return_value=[SimpleNamespace(message_id=30), SimpleNamespace(message_id=31)]),
        )
        self.stack.enter_context(patch.object(state, "aiogram_bot", self.bot))
        self.stack.enter_context(patch.object(state, "media_group_cache", {}))
        self.stack.enter_context(patch.object(bot_events, "get_config", return_value={"sync": {}, "app": {}}))
        self.stack.enter_context(patch.object(bot_events, "is_type_allowed", AsyncMock(return_value=True)))
        self.stack.enter_context(patch.object(bot_events.db, "apply_message_filters", AsyncMock(return_value=(False, "reply"))))
        self.stack.enter_context(patch.object(bot_events.db, "save_msg_mapping", AsyncMock()))
        self.stack.enter_context(patch.object(bot_events.db, "add_msg_log", AsyncMock()))
        self.stack.enter_context(patch.object(bot_events, "begin_saved_messages_operation", AsyncMock(return_value=False)))
        self.stack.enter_context(patch.object(bot_events, "finish_saved_messages_operation", AsyncMock()))
        self.stack.enter_context(patch.object(bot_events, "resolve_destination_chat_id", AsyncMock(side_effect=lambda kind, target, user: 999 if kind == "saved" else target)))
        self.stack.enter_context(patch.object(bot_events, "build_link_rewrite_context", AsyncMock(return_value={})))
        self.stack.enter_context(patch.object(bot_events, "rewrite_message_links", AsyncMock(return_value=("reply", 0))))
        self.resolve = self.stack.enter_context(patch.object(bot_events, "resolve_reply_for_forward", AsyncMock(return_value=22)))

    async def test_single_reply_keeps_parent_for_bot_user_and_saved_destinations(self):
        mappings = [
            {"target_id": -10020, "target_type": "channel", "realtime_sender": "bot"},
            {"target_id": -30, "target_type": "channel", "realtime_sender": "user"},
            {"target_id": -1, "target_type": "saved", "realtime_sender": "user"},
        ]
        with patch.object(bot_events.db, "get_target_channel_mappings", AsyncMock(return_value=mappings)), patch.object(
            bot_events, "_send_realtime_text_with_identity", AsyncMock(return_value=SentResult(40, "user:999"))
        ) as user_send:
            await bot_events.handle_new_post(message())
        self.assertEqual([call.args for call in self.resolve.await_args_list], [
            (-10010, -10020, 12, 11), (-10010, -30, 12, 11), (-10010, -1, 12, 11),
        ])
        self.assertEqual(self.bot.copy_message.await_args.kwargs["reply_parameters"].message_id, 22)
        self.assertEqual([(call.args[0], call.args[2]) for call in user_send.await_args_list], [(-30, 22), (999, 22)])

    async def test_quote_uses_real_bot_method_parameters_for_copy_and_rewritten_content(self):
        mappings = [{"target_id": -10020, "target_type": "channel", "realtime_sender": "bot"}]
        quote = {"text": "original", "position": 0,
                 "entities": [{"type": "bold", "offset": 0, "length": 8}]}
        for media, changed, method_type in ((False, False, CopyMessage), (False, True, SendMessage), (True, True, CopyMessage)):
            with self.subTest(media=media, changed=changed):
                session = AsyncMock(return_value=SimpleNamespace(message_id=30))
                bot = Bot(token="123456:TEST_TOKEN", session=session)
                msg = message(album=media).model_copy(update={"media_group_id": None})
                with patch.object(state, "aiogram_bot", bot), \
                     patch.object(bot_events.db, "get_target_channel_mappings", AsyncMock(return_value=mappings)), \
                     patch.object(bot_events, "get_quote_payload", return_value=quote), \
                     patch.object(bot_events, "rewrite_message_links", AsyncMock(return_value=("changed" if changed else "reply", 0))):
                    await bot_events.handle_new_post(msg)
                session.assert_awaited_once()
                method = session.await_args.args[1]
                self.assertIsInstance(method, method_type)
                self.assertEqual(method.reply_parameters.message_id, 22)
                self.assertEqual(method.reply_parameters.quote, "original")
                self.assertEqual(method.reply_parameters.quote_position, 0)
                self.assertEqual(method.reply_parameters.quote_entities[0].type, "bold")

    async def test_album_reply_keeps_parent_on_group_send(self):
        cache_key = (-10010, "album")
        state.media_group_cache[cache_key] = [message(12, album=True), message(13, album=True)]
        await bot_events._process_realtime_media_group(
            cache_key, -10010, [{"target_id": -10020, "realtime_sender": "bot"}], "Source",
        )
        self.resolve.assert_awaited_once_with(-10010, -10020, 12, 11)
        self.assertEqual(self.bot.send_media_group.await_args.kwargs["reply_parameters"].message_id, 22)
        self.bot.copy_messages.assert_not_awaited()

    def test_pyrogram_and_json_reply_ids_still_work(self):
        self.assertEqual(get_reply_source_msg_id(SimpleNamespace(reply_to_message_id=8), "api"), 8)
        self.assertEqual(get_reply_source_msg_id({"reply_to_message_id": 9}, "json"), 9)
        self.assertIsNone(get_reply_source_msg_id(SimpleNamespace(), "api"))
