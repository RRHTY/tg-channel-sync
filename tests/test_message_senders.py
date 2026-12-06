"""真实 SDK 编辑请求与持久发送身份；所有传输都替换为本地回执。"""
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import tempfile
import unittest

import aiosqlite
from aiogram import Bot
from aiogram.methods import EditMessageCaption, EditMessageText
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import Message
from pyrogram import Client, raw
from pyrogram.enums import ChatType

import database as db
from services import message_senders
from services.message_senders import SentResult, resolve_message_editor, sender_identity
from storage import connection, schema, state as db_state
from sync_worker.realtime.bot_edit import edit_realtime_message
from sync_worker.realtime import bot_events, bot_media
from sync_worker.json_import import process as json_sync
from sync_worker.runtime.state import DeliveryGuard, record_success
from telegram_runtime import state


class MessageSenderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")))
        await db.close_db()
        self.stack.enter_context(patch.object(db_state, "DB_FILE", str(self.directory / "data.db")))
        self.stack.enter_context(patch.object(connection, "ensure_runtime_dirs", lambda: None))
        self.stack.enter_context(patch.object(schema, "pyrogram_user_session_base", return_value=self.directory / "session"))
        self.stack.enter_context(patch.object(state, "upload_bots", []))
        db.clear_saved_message_account()
        await db.init_db()
        self.bot = Bot("123456:TEST_TOKEN", session=AsyncMock(return_value=True))
        self.user = Client("offline", in_memory=True, api_id=1, api_hash="0" * 32)
        self.user.me = SimpleNamespace(id=999, is_bot=False)
        self.user.is_initialized = True
        self.user.resolve_peer = AsyncMock(return_value=raw.types.InputPeerChat(chat_id=30))
        self.user.invoke = AsyncMock(return_value=SimpleNamespace(updates=[]))
        self.user.get_messages = AsyncMock()

    async def asyncTearDown(self):
        await db.close_db()
        db.clear_saved_message_account()

    async def test_migration_preserves_existing_rows_with_unknown_sender(self):
        async with aiosqlite.connect(self.directory / "legacy.db") as conn:
            await conn.execute("CREATE TABLE channel_mappings(source_id INTEGER, target_id INTEGER)")
            await conn.execute("CREATE TABLE message_mappings(source_channel_id INTEGER, source_msg_id INTEGER, target_channel_id INTEGER, target_msg_id INTEGER)")
            await conn.execute("INSERT INTO message_mappings VALUES(-1001, 10, -30, 20)")
            await schema._migrate_message_mappings(conn)
            await schema._migrate_message_mappings(conn)
            row = await (await conn.execute("SELECT source_msg_id, target_msg_id, sender_identity FROM message_mappings")).fetchone()
        self.assertEqual(row, (10, 20, None))

    async def test_mapping_keeps_original_sender_until_explicit_overwrite(self):
        await db.save_msg_mapping(-1001, 10, -30, 20, sender_identity="user:999")
        await db.save_msg_mapping(-1001, 10, -30, 21, sender_identity="bot:123456")
        self.assertEqual(await db.get_message_sender_identity(-1001, 10, -30), "user:999")
        self.assertEqual(await db.get_target_msg_id(-1001, 10, -30), 20)
        await db.save_msg_mapping(-1001, 10, -30, 21, overwrite=True, sender_identity="bot:123456")
        self.assertEqual(await db.get_message_sender_identity(-1001, 10, -30), "bot:123456")

    async def test_actual_user_identity_wins_over_current_bot_mapping(self):
        await db.save_msg_mapping(-1001, 10, -30, 20, sender_identity="user:999")
        client, as_user = await resolve_message_editor(-1001, 10, -30, 20, "channel", self.bot, self.user)
        self.assertIs(client, self.user)
        self.assertTrue(as_user)
        self.user.get_messages.assert_not_awaited()

    async def test_original_upload_bot_is_selected_from_pool(self):
        other = Bot("654321:TEST_TOKEN", session=AsyncMock(return_value=True))
        state.upload_bots = [{"client": other}]
        await db.save_msg_mapping(-1001, 10, -30, 20, sender_identity=sender_identity(other))
        client, as_user = await resolve_message_editor(-1001, 10, -30, 20, "channel", self.bot, self.user)
        self.assertIs(client, other)
        self.assertFalse(as_user)

    async def test_changed_or_unavailable_user_never_uses_other_identity(self):
        await db.save_msg_mapping(-1001, 10, -30, 20, sender_identity="user:888")
        with self.assertRaisesRegex(ValueError, "发送账号当前不可用"):
            await resolve_message_editor(-1001, 10, -30, 20, "channel", self.bot, self.user)
        self.user.get_messages.assert_not_awaited()

    async def test_legacy_basic_group_is_rejected_without_reading_same_number(self):
        await db.save_msg_mapping(-1001, 10, -30, 20)
        self.user.get_messages.return_value = SimpleNamespace(from_user=self.user.me)
        with self.assertRaisesRegex(ValueError, "基础群消息 ID"):
            await resolve_message_editor(-1001, 10, -30, 20, "channel", self.bot, self.user)
        self.user.get_messages.assert_not_awaited()
        self.bot.session.assert_not_awaited()

    async def test_legacy_supergroup_requires_reliable_visible_author(self):
        await db.save_msg_mapping(-1001, 10, -10030, 20)
        self.user.get_messages.return_value = SimpleNamespace(from_user=self.user.me)
        client, as_user = await resolve_message_editor(-1001, 10, -10030, 20, "channel", self.bot, self.user)
        self.assertIs(client, self.user)
        self.assertTrue(as_user)
        self.user.get_messages.return_value = SimpleNamespace(from_user=None)
        with self.assertRaisesRegex(ValueError, "作者无法确认"):
            await resolve_message_editor(-1001, 10, -10030, 20, "channel", self.bot, self.user)

    async def test_real_user_edit_requests_keep_spoiler_and_code_language(self):
        html = '<tg-spoiler>secret</tg-spoiler><pre><code class="language-python">print(1)</code></pre>'
        for has_media in (False, True):
            await edit_realtime_message(self.user, -30, 20, html, has_media, as_user=True)
            query = self.user.invoke.await_args.args[0]
            self.assertIsInstance(query, raw.functions.messages.EditMessage)
            self.assertEqual(query.id, 20)
            self.assertEqual(query.message, "secretprint(1)")
            self.assertIsInstance(query.entities[0], raw.types.MessageEntitySpoiler)
            self.assertEqual(query.entities[1].language, "python")
        self.bot.session.assert_not_awaited()

    async def test_legacy_anonymous_channel_keeps_primary_bot_edit_path(self):
        await db.save_msg_mapping(-1001, 10, -10030, 20)
        self.user.get_messages.return_value = SimpleNamespace(from_user=None, chat=SimpleNamespace(type=ChatType.CHANNEL))
        client, as_user = await resolve_message_editor(-1001, 10, -10030, 20, "channel", self.bot, self.user)
        self.assertIs(client, self.bot)
        self.assertFalse(as_user)
        self.user.get_messages.assert_awaited_once_with(-10030, 20)

    async def test_legacy_channel_without_user_requires_bot_chat_confirmation(self):
        await db.save_msg_mapping(-1001, 10, -10030, 20)
        self.bot.session.return_value = SimpleNamespace(type="channel")
        client, as_user = await resolve_message_editor(-1001, 10, -10030, 20, "channel", self.bot, None)
        self.assertIs(client, self.bot)
        self.assertFalse(as_user)
        self.bot.session.return_value = SimpleNamespace(type="supergroup")
        with self.assertRaisesRegex(ValueError, "读取目标作者"):
            await resolve_message_editor(-1001, 10, -10030, 20, "channel", self.bot, None)

    async def test_legacy_anonymous_supergroup_still_requires_author(self):
        await db.save_msg_mapping(-1001, 10, -10030, 20)
        self.user.get_messages.return_value = SimpleNamespace(from_user=None, chat=SimpleNamespace(type=ChatType.SUPERGROUP))
        with self.assertRaisesRegex(ValueError, "作者无法确认"):
            await resolve_message_editor(-1001, 10, -10030, 20, "channel", self.bot, self.user)
        self.bot.session.assert_not_awaited()

    async def test_real_bot_edit_signatures_for_text_and_caption(self):
        for has_media, kind in ((False, EditMessageText), (True, EditMessageCaption)):
            await edit_realtime_message(self.bot, -10030, 20, "<b>edited</b>", has_media, as_user=False)
            request = self.bot.session.await_args.args[1]
            self.assertIsInstance(request, kind)
            self.assertEqual(request.message_id, 20)
            self.assertEqual(request.parse_mode, "HTML")

    async def test_guard_records_successful_fallback_client_and_mapping(self):
        guard = DeliveryGuard(-1001, -30, [10])
        with self.assertRaisesRegex(RuntimeError, "limit"):
            await guard.send(AsyncMock(side_effect=RuntimeError("limit")), client=self.bot)
        self.assertIsNone(guard.sender_identity)
        result = await guard.send(AsyncMock(return_value=SimpleNamespace(id=20)), client=self.user)
        await record_success(-1001, -30, 10, result.id, **guard.mapping_kwargs)
        self.assertEqual(await db.get_message_sender_identity(-1001, 10, -30), "user:999")
        self.assertIsNone(await db.get_message_delivery(-1001, 10, -30))

    async def test_guard_unwraps_json_selected_sender_result(self):
        guard = DeliveryGuard(-1001, -30, [10])
        original = SimpleNamespace(id=20)
        result = await guard.send(AsyncMock(return_value=SentResult(original, "user:999")))
        self.assertIs(result, original)
        self.assertEqual(guard.sender_identity, "user:999")

    async def test_realtime_upload_fallback_identity_is_saved_and_used_for_edit(self):
        source = Message.model_validate({
            "message_id": 10, "date": 1700000000, "chat": {"id": -1001, "type": "channel"},
            "caption": "caption", "photo": [{"file_id": "photo", "file_unique_id": "unique", "width": 10, "height": 10}],
        })
        media_path = self.directory / "photo.jpg"
        media_path.write_bytes(b"fixture")
        mapping = {"target_id": -30, "realtime_sender": "bot", "realtime_hash_perturb": True, "realtime_fallback_to_user": True}
        with ExitStack() as stack:
            stack.enter_context(patch.object(state, "aiogram_bot", self.bot))
            stack.enter_context(patch.object(state, "pyro_user_app", self.user))
            stack.enter_context(patch.object(bot_events.db, "get_target_channel_mappings", AsyncMock(return_value=[mapping])))
            stack.enter_context(patch.object(bot_events, "is_type_allowed", AsyncMock(return_value=True)))
            stack.enter_context(patch.object(bot_events.db, "apply_message_filters", AsyncMock(return_value=(False, "caption"))))
            stack.enter_context(patch.object(bot_events, "build_link_rewrite_context", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(bot_events, "rewrite_message_links", AsyncMock(return_value=("caption", 0))))
            stack.enter_context(patch.object(bot_events, "resolve_reply_for_forward", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(bot_media, "_download_realtime_media", AsyncMock(return_value=str(media_path))))
            stack.enter_context(patch.object(bot_media, "prepare_media_for_send", AsyncMock(return_value=str(media_path))))
            stack.enter_context(patch.object(bot_media, "_resolve_realtime_upload_target", AsyncMock(return_value={"sender": "user", "client": self.user})))
            stack.enter_context(patch.object(bot_media, "dynamic_send", AsyncMock(return_value=SimpleNamespace(id=20))))
            await bot_events.handle_new_post(source)
            self.assertEqual(await db.get_message_sender_identity(-1001, 10, -30), "user:999")
            await bot_events.handle_edited_post(source)
        self.assertIsInstance(self.user.invoke.await_args.args[0], raw.functions.messages.EditMessage)
        self.assertEqual(self.user.invoke.await_args.args[0].id, 20)
        self.bot.session.assert_not_awaited()

    async def test_json_bot_frequency_fallback_returns_actual_user_identity(self):
        self.user.send_message = AsyncMock(return_value=SimpleNamespace(id=20))
        self.bot.session.side_effect = TelegramRetryAfter(method=EditMessageText(chat_id=-30, message_id=1, text="x"), message="Too Many Requests: retry after 1", retry_after=1)
        guard = DeliveryGuard(-1001, -30, [10])
        with patch.object(json_sync.bot_engine, "pyro_user_app", self.user), \
             patch.object(json_sync.bot_engine, "mark_upload_bot_cooldown", AsyncMock()), \
             patch.object(json_sync, "_select_json_upload_target", AsyncMock(return_value={"sender": "user", "client": self.user})):
            sent = await guard.send(lambda: json_sync._send_json_text_via_bot(
                {"sender": "bot", "client": self.bot}, "bot", True, -30, "body", None, 10,
            ))
        self.assertEqual(sent.id, 20)
        self.assertEqual(guard.sender_identity, "user:999")
        await record_success(-1001, -30, 10, sent.id, **guard.mapping_kwargs)
        self.assertEqual(await db.get_message_sender_identity(-1001, 10, -30), "user:999")

    async def test_json_split_text_records_first_part_identity_after_later_fallback(self):
        self.user.send_message = AsyncMock(return_value=SimpleNamespace(id=20))
        self.bot.session.side_effect = [
            SimpleNamespace(message_id=30),
            TelegramRetryAfter(method=EditMessageText(chat_id=-30, message_id=1, text="x"), message="Too Many Requests: retry after 1", retry_after=1),
        ]
        guard = DeliveryGuard(-1001, -30, [10])
        with patch.object(json_sync.bot_engine, "pyro_user_app", self.user), \
             patch.object(json_sync.bot_engine, "mark_upload_bot_cooldown", AsyncMock()), \
             patch.object(json_sync, "_select_json_upload_target", AsyncMock(return_value={"sender": "user", "client": self.user})):
            sent = await guard.send(lambda: json_sync._send_json_text_via_bot(
                {"sender": "bot", "client": self.bot}, "bot", True, -30, "A" * 4200, None, 10,
            ))
        self.assertEqual(sent.message_id, 30)
        self.assertEqual(guard.sender_identity, "bot:123456")
        self.user.send_message.assert_awaited_once()
        self.assertEqual(len(self.user.send_message.await_args.kwargs["text"]), 104)
