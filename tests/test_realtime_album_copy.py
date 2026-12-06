"""使用真实 aiogram Bot 方法构造请求，防止宽松 mock 掩盖不支持的参数。"""
import unittest
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.methods import CopyMessage, CopyMessages, SendMediaGroup
from aiogram.types import Message, MessageId

from sync_worker.realtime import bot_events
from telegram_runtime import state


def album_item(message_id, kind="photo", caption="original"):
    payload = {"message_id": message_id, "date": 1700000000,
               "chat": {"id": -1001, "type": "channel", "title": "Source"},
               "media_group_id": "album", "caption": caption}
    media = {"file_id": f"{kind}-{message_id}", "file_unique_id": str(message_id)}
    if kind in {"photo", "video"}:
        media.update(width=10, height=20)
        payload.update(has_media_spoiler=True, show_caption_above_media=True)
    if kind in {"video", "audio"}:
        media["duration"] = 2
    payload[kind] = [media] if kind == "photo" else media
    return Message.model_validate(payload)


class RealtimeAlbumCopyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.requests = []

        async def request(bot, method, **kwargs):
            self.requests.append(method)
            if isinstance(method, SendMediaGroup):
                return [album_item(101), album_item(102)]
            if isinstance(method, CopyMessages):
                return [MessageId(message_id=101), MessageId(message_id=102)]
            if isinstance(method, CopyMessage):
                return MessageId(message_id=101)
            raise AssertionError(type(method).__name__)

        self.bot = Bot(token="123456:TEST_TOKEN", session=AsyncMock(side_effect=request))
        self.stack.enter_context(patch.object(state, "aiogram_bot", self.bot))
        self.stack.enter_context(patch.object(state, "media_group_cache", {}))
        self.stack.enter_context(patch.object(bot_events, "_realtime_sync_options", return_value={"include_external_source_header": False, "sender": "bot", "hash_perturb": False}))
        self.stack.enter_context(patch.object(bot_events, "_realtime_needs_reupload", return_value=False))
        self.filters = self.stack.enter_context(patch.object(bot_events.db, "apply_message_filters", AsyncMock(side_effect=lambda text, *_: (False, text))))
        self.mapping = self.stack.enter_context(patch.object(bot_events.db, "save_msg_mapping", AsyncMock()))
        self.stack.enter_context(patch.object(bot_events.db, "add_msg_log", AsyncMock()))
        self.stack.enter_context(patch.object(bot_events, "begin_saved_messages_operation", AsyncMock(return_value=False)))
        self.stack.enter_context(patch.object(bot_events, "finish_saved_messages_operation", AsyncMock()))
        self.stack.enter_context(patch.object(bot_events, "resolve_destination_chat_id", AsyncMock(return_value=-1002)))
        self.reply = self.stack.enter_context(patch.object(bot_events, "resolve_reply_for_forward", AsyncMock(return_value=None)))
        self.stack.enter_context(patch.object(bot_events, "build_link_rewrite_context", AsyncMock(return_value={})))
        self.rewrite = self.stack.enter_context(patch.object(bot_events, "rewrite_message_links", AsyncMock(side_effect=lambda text, *_: (text, 0))))

    async def run_album(self, group):
        state.media_group_cache[(-1001, "album")] = group
        await bot_events._process_realtime_media_group((-1001, "album"), -1001, [{"target_id": -1002}], "Source")

    async def test_reply_uses_file_ids_and_valid_quote_parameters_for_each_album_type(self):
        for kind in ("photo", "video", "document", "audio"):
            with self.subTest(kind=kind):
                self.requests.clear()
                self.reply.return_value = 90
                with patch.object(bot_events, "get_quote_payload", return_value={"text": "引用", "position": 0, "entities": None}):
                    await self.run_album([album_item(1, kind), album_item(2, kind)])
                self.assertEqual(len(self.requests), 1)
                method = self.requests[0]
                self.assertIsInstance(method, SendMediaGroup)
                self.assertEqual([item.media for item in method.media], [f"{kind}-1", f"{kind}-2"])
                self.assertEqual(method.reply_parameters.message_id, 90)
                self.assertEqual(method.reply_parameters.quote, "引用")
                self.assertEqual(method.reply_parameters.quote_position, 0)
                self.assertIsNone(method.reply_to_message_id)
                if kind in {"photo", "video"}:
                    self.assertTrue(all(item.has_spoiler and item.show_caption_above_media for item in method.media))

    async def test_unchanged_album_keeps_copy_messages_fast_path(self):
        await self.run_album([album_item(1), album_item(2)])
        self.assertEqual(len(self.requests), 1)
        method = self.requests[0]
        self.assertIsInstance(method, CopyMessages)
        self.assertEqual(method.message_ids, [1, 2])
        self.assertNotIn("reply_to_message_id", method.model_dump(exclude_none=True))

    async def test_replacement_and_link_rewrite_keep_individual_captions_in_album(self):
        self.filters.side_effect = lambda text, *_: (False, text.replace("original", "changed"))
        self.rewrite.side_effect = lambda text, *_: (text.replace("/source/1", "/target/101"), 1)
        await self.run_album([album_item(1, caption="original https://t.me/source/1"), album_item(2, caption="")])
        self.assertEqual(len(self.requests), 1)
        method = self.requests[0]
        self.assertIsInstance(method, SendMediaGroup)
        self.assertEqual([item.caption for item in method.media], ["changed https://t.me/target/101", ""])
        self.assertEqual(self.mapping.await_count, 2)

    async def test_blocked_album_is_not_sent(self):
        self.filters.side_effect = lambda text, *_: (text == "blocked", text)
        await self.run_album([album_item(1), album_item(2, caption="blocked")])
        self.assertEqual(self.requests, [])
        self.mapping.assert_not_awaited()

    async def test_one_remaining_item_uses_copy_message_with_reply(self):
        self.reply.return_value = 90
        await self.run_album([album_item(1)])
        self.assertEqual(len(self.requests), 1)
        self.assertIsInstance(self.requests[0], CopyMessage)
        self.assertEqual(self.requests[0].reply_parameters.message_id, 90)
