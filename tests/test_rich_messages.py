"""富消息的真实对象结构、跨样式过滤与各发送入口回归。"""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import unittest

from aiogram.types import Message
from sync_worker.rich_messages.content import (
    get_rich_message, filter_rich_message, rich_plain_text, rich_type_allowed, to_input_rich_message,
)
from sync_worker.rich_messages.bot_api import SendRichMessage, EditRichMessage, send_rich_message, rich_reply_parameters
from sync_worker.rich_messages import realtime, json_import
from sync_worker.rich_messages import history as rich_history
from sync_worker.rich_messages.user_copy import copy_rich_message_via_user


def sample():
    return {"blocks": [
        {"type": "heading", "size": 1, "text": "报告"},
        {"type": "paragraph", "text": [{"type": "bold", "text": "屏蔽"}, "词测试", {"type": "url", "text": "链接", "url": "https://example.com/屏蔽词"}]},
        {"type": "table", "cells": [[{"text": "表格", "align": "left", "valign": "top"}]]},
        {"type": "details", "summary": "更多", "blocks": [{"type": "paragraph", "text": "保留内容"}]},
    ]}


def message():
    return Message(message_id=1, date=datetime.now(timezone.utc), chat={"id": -1001, "type": "channel"}, rich_message=sample())


class RichContentTests(unittest.TestCase):
    def test_mtproto_fractional_media_duration_becomes_bot_integer_seconds(self):
        rich = {"blocks": [{"type": "video", "video": {
            "type": "video", "media": "video-file", "duration": 1.024,
        }}]}
        output = to_input_rich_message(rich)
        self.assertEqual(output["blocks"][0]["video"]["duration"], 1)
        self.assertIsInstance(output["blocks"][0]["video"]["duration"], int)
        self.assertEqual(rich["blocks"][0]["video"]["duration"], 1.024)

    def test_aiogram_keeps_new_api_field(self):
        self.assertEqual(get_rich_message(message()), sample())

    def test_cross_style_replacement_keeps_structure_and_urls(self):
        original = sample()
        dropped, result = filter_rich_message(original, [(1, "replace", "屏蔽词", "替换", 0, True, 0)])
        self.assertFalse(dropped)
        self.assertIn("替换测试链接", rich_plain_text(result))
        self.assertEqual(result["blocks"][1]["text"][0], {"type": "bold", "text": "替换"})
        self.assertEqual(result["blocks"][1]["text"][2]["url"], "https://example.com/屏蔽词")
        self.assertEqual(result["blocks"][2:], original["blocks"][2:])
        self.assertEqual(original, sample())

    def test_drop_joins_nested_styles_and_applies_rule_order(self):
        self.assertTrue(filter_rich_message(sample(), [(1, "drop", "屏蔽词", "", 0, True, 0)])[0])
        rules = [(1, "replace", "屏蔽词", "安全", 0, True, 0), (2, "drop", "屏蔽词", "", 0, True, 1)]
        self.assertFalse(filter_rich_message(sample(), rules)[0])
        self.assertFalse(filter_rich_message(sample(), [(1, "drop", "屏蔽词", "", 0, False, 0)])[0])

    def test_media_adapter_and_global_filter(self):
        rich = {"blocks": [{"type": "photo", "photo": [{"file_id": "small"}, {"file_id": "large", "width": 50, "height": 50}], "has_spoiler": True}, {"type": "document", "document": {"file_id": "file", "file_name": "blocked.txt"}}]}
        outgoing = to_input_rich_message(rich)
        self.assertEqual(outgoing["blocks"][0]["photo"]["media"], "large")
        self.assertTrue(outgoing["blocks"][0]["photo"]["has_spoiler"])
        self.assertNotIn("file_name", outgoing["blocks"][1]["document"])
        self.assertFalse(rich_type_allowed(rich, {"sync_photo": "0"}))
        self.assertTrue(rich_type_allowed(rich, {"sync_text": "0"}))
        self.assertTrue(filter_rich_message(rich, [(1, "skip_media", "blocked", "", 0, True, 0)])[0])

    def test_input_media_is_preserved(self):
        rich = {"blocks": [{"type": "photo", "photo": {"type": "photo", "media": "photos/test.jpg"}}]}
        self.assertEqual(to_input_rich_message(rich), rich)

    def test_rich_quote_uses_rich_texts_and_retains_zero_position(self):
        params = rich_reply_parameters(7, {"rich_texts": [{"type": "bold", "text": "引用"}], "position": 0})
        # 检查实际发送结构，兼容依赖将新字段解析为类型对象的版本。
        payload = params.model_dump(exclude_none=True)
        self.assertEqual(payload["quote_rich_texts"], [{"type": "bold", "text": "引用"}])
        self.assertEqual(payload["quote_position"], 0)

    def test_inline_button_text_is_filtered_but_copy_payload_is_not(self):
        rich = {"blocks": [
            {"type": "paragraph", "text": ["before ", {"type": "button", "button": {"text": "BLOCKED", "copy_text": {"text": "secret_payload"}}}, " after"]},
            {"type": "buttons", "buttons": [{"text": "copy", "copy_text": {"text": "secret_payload"}}]},
        ]}
        self.assertIn("before BLOCKED after", rich_plain_text(rich))
        self.assertNotIn("secret_payload", rich_plain_text(rich))
        self.assertTrue(filter_rich_message(rich, [(1, "drop", "BLOCKED", "", 0, True, 0)])[0])
        _, changed = filter_rich_message(rich, [(1, "replace", "secret_payload", "changed", 0, True, 0)])
        self.assertEqual(changed, rich)

    def test_explicit_local_media_name_is_filtered_without_treating_id_as_text(self):
        rich = {"blocks": [{"type": "document", "document": {"type": "document", "media": "not-a-visible-file-id"}}]}
        rules = [(1, "skip_media", "blocked", "", 0, True, 0)]
        self.assertTrue(filter_rich_message(rich, rules, file_names=["blocked.txt"])[0])
        self.assertFalse(filter_rich_message(rich, [(1, "drop", "not-a-visible", "", 0, True, 0)])[0])


class RichRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async def direct(action):
            return await action()
        self.realtime_guard = SimpleNamespace(send=AsyncMock(side_effect=direct), mark_unconfirmed=AsyncMock())
        patcher = patch.object(realtime, "DeliveryGuard", return_value=self.realtime_guard)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_bot_method_serializes_structured_message(self):
        bot = AsyncMock(return_value=SimpleNamespace(message_id=10))
        await send_rich_message(bot, -1002, sample(), 8)
        method = bot.call_args.args[0]
        self.assertIsInstance(method, SendRichMessage)
        self.assertEqual(method.__api_method__, "sendRichMessage")
        self.assertEqual(method.reply_parameters.message_id, 8)
        self.assertEqual(method.rich_message, sample())

    async def test_realtime_plain_copy_and_changed_rich_send(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                msg = message()
                bot = SimpleNamespace(copy_message=AsyncMock(return_value=SimpleNamespace(message_id=10)))
                rules = [(1, "replace", "屏蔽词", "安全", 0, True, 0)] if changed else []
                with patch.object(realtime.db, "get_all_settings", AsyncMock(return_value={})), \
                     patch.object(realtime.db, "get_all_filter_rules", AsyncMock(return_value=rules)), \
                     patch.object(realtime.db, "add_msg_log", AsyncMock()), \
                     patch.object(realtime.db, "save_msg_mapping", AsyncMock()) as mapping, \
                     patch.object(realtime, "build_link_rewrite_context", AsyncMock(return_value={})), \
                     patch.object(realtime, "rewrite_rich_links", AsyncMock(side_effect=lambda rich, *_: (rich, 0))), \
                     patch.object(realtime, "resolve_reply_for_forward", AsyncMock(return_value=None)), \
                     patch.object(realtime, "send_rich_message", AsyncMock(return_value=SimpleNamespace(message_id=10))) as send, \
                     patch("sync_worker.realtime.bot_media._realtime_sync_options", return_value={"sender": "bot", "include_external_source_header": False}):
                    await realtime.sync_rich_post(msg, [{"target_id": -1002}], bot, None)
                mapping.assert_awaited_once_with(-1001, 1, -1002, 10, sender_identity=None)
                self.assertEqual(send.await_count, int(changed))
                self.assertEqual(bot.copy_message.await_count, int(not changed))

    async def test_blocked_rich_message_is_not_sent(self):
        bot = AsyncMock()
        with patch.object(realtime.db, "get_all_settings", AsyncMock(return_value={})), \
             patch.object(realtime.db, "get_all_filter_rules", AsyncMock(return_value=[(1, "drop", "屏蔽词", "", 0, True, 0)])), \
             patch.object(realtime.db, "add_msg_log", AsyncMock()):
            await realtime.sync_rich_post(message(), [{"target_id": -1002}], bot, None)
        bot.assert_not_called()

    async def test_edit_uses_rich_message_without_empty_text(self):
        bot = AsyncMock(return_value=message())
        with patch.object(realtime, "prepare_rich_message", AsyncMock(return_value=sample())), \
             patch.object(realtime.db, "get_target_channel_mappings", AsyncMock(return_value=[])), \
             patch.object(realtime, "resolve_message_editor", AsyncMock(return_value=(bot, False))), \
             patch.object(realtime.db, "add_msg_log", AsyncMock()), \
             patch.object(realtime, "build_link_rewrite_context", AsyncMock(return_value={})), \
             patch.object(realtime, "rewrite_rich_links", AsyncMock(return_value=(sample(), 0))):
            await realtime.sync_rich_edit(message(), [(-1002, 10, "channel")], bot)
        self.assertIsInstance(bot.call_args.args[0], EditRichMessage)
        self.assertNotIn("text", bot.call_args.args[0].model_dump(exclude_none=True))

    async def test_json_rich_uses_delivery_guard_and_records_result(self):
        rich = sample()
        guard = SimpleNamespace(owner_user_id=0, send=AsyncMock(side_effect=lambda action: action()))
        # AsyncMock does not await the action returned by its side effect.
        async def guarded(action):
            return await action()
        guard.send.side_effect = guarded
        with patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[])), \
             patch.object(json_import.db, "add_msg_log", AsyncMock()), \
             patch.object(json_import, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(json_import, "resolve_reply_target", AsyncMock(return_value=4)), \
             patch.object(json_import, "rewrite_rich_links", AsyncMock(return_value=(rich, 0))), \
             patch.object(json_import, "DeliveryGuard", return_value=guard), \
             patch.object(json_import, "record_success", AsyncMock()) as record, \
             patch.object(json_import, "send_rich_message", AsyncMock(return_value=SimpleNamespace(message_id=50))) as send:
            result = await json_import.import_rich_message(
                {"id": 8, "rich_message": rich}, bot=object(), source_id=-1001,
                target_id=-1002, chat_id=-1002, sender="bot", force_send=False,
                settings={}, link_context={}, json_dir="temp",
            )
        self.assertEqual(result, "sent_mapped")
        guard.send.assert_awaited_once()
        self.assertEqual(send.call_args.args[2], rich)
        self.assertEqual(send.call_args.args[3], 4)
        record.assert_awaited_once_with(-1001, -1002, 8, 50, force_send=False, owner_user_id=0, sender_identity=None)

    async def test_json_user_does_not_silently_downgrade_rich_content(self):
        with patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[])), \
             patch.object(json_import.db, "add_msg_log", AsyncMock()) as log, \
             patch.object(json_import, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(json_import, "rewrite_rich_links", AsyncMock(return_value=(sample(), 0))), \
             patch.object(json_import, "resolve_reply_target", AsyncMock(return_value=None)), \
             patch.object(json_import, "send_rich_message", AsyncMock()) as send:
            result = await json_import.import_rich_message(
                {"id": 8, "rich_message": sample()}, bot=object(), source_id=-1001,
                target_id=-1, chat_id=1, sender="user", force_send=False,
                settings={}, link_context={}, json_dir="temp",
            )
        self.assertEqual(result, "failed")
        send.assert_not_awaited()
        self.assertIn("辅助账号未登录", log.call_args.args[1])

    async def test_user_copy_uses_server_forward_with_reply(self):
        from pyrogram import raw
        user = SimpleNamespace(
            rnd_id=lambda: 123,
            resolve_peer=AsyncMock(side_effect=[raw.types.InputPeerChannel(channel_id=1, access_hash=0), raw.types.InputPeerSelf()]),
            invoke=AsyncMock(return_value=SimpleNamespace(updates=[raw.types.UpdateMessageID(id=50, random_id=123)])),
        )
        sent = await copy_rich_message_via_user(user, -1001, 1, 7, 4)
        self.assertEqual(sent.message_id, 50)
        request = user.invoke.call_args.args[0]
        self.assertTrue(request.drop_author)
        self.assertEqual(request.reply_to.reply_to_msg_id, 4)
        self.assertEqual(request.random_id, [123])

    async def test_saved_copy_locks_account_until_mapping_is_saved(self):
        with patch.object(realtime, "prepare_rich_message", AsyncMock(return_value=sample())), \
             patch.object(realtime.db, "add_msg_log", AsyncMock()), \
             patch.object(realtime.db, "save_msg_mapping", AsyncMock()) as mapping, \
             patch.object(realtime, "begin_saved_messages_operation", AsyncMock(return_value=True)) as begin, \
             patch.object(realtime, "finish_saved_messages_operation", AsyncMock()) as finish, \
             patch.object(realtime, "resolve_destination_chat_id", AsyncMock(return_value=1234)), \
             patch.object(realtime, "build_link_rewrite_context", AsyncMock(return_value={})), \
             patch.object(realtime, "rewrite_rich_links", AsyncMock(return_value=(sample(), 0))), \
             patch.object(realtime, "resolve_reply_for_forward", AsyncMock(return_value=7)), \
             patch.object(realtime, "copy_rich_message_via_user", AsyncMock(return_value=SimpleNamespace(message_id=50))) as copy, \
             patch("sync_worker.realtime.bot_media._realtime_sync_options", return_value={"sender": "user", "include_external_source_header": False}):
            user = object()
            await realtime.sync_rich_post(message(), [{"target_id": -1, "target_type": "saved"}], object(), user)
        begin.assert_awaited_once_with("saved", -1)
        copy.assert_awaited_once_with(user, -1001, 1, 1234, 7)
        mapping.assert_awaited_once_with(-1001, 1, -1, 50, sender_identity=None)
        finish.assert_awaited_once_with(True)

    async def test_user_send_failure_does_not_bypass_replacement_with_copy(self):
        altered = sample()
        altered["blocks"][0]["text"] = "改后标题"
        with patch.object(realtime, "prepare_rich_message", AsyncMock(return_value=altered)), \
             patch.object(realtime.db, "add_msg_log", AsyncMock()) as log, \
             patch.object(realtime, "build_link_rewrite_context", AsyncMock(return_value={})), \
             patch.object(realtime, "rewrite_rich_links", AsyncMock(return_value=(altered, 0))), \
             patch.object(realtime, "resolve_reply_for_forward", AsyncMock(return_value=None)), \
             patch.object(realtime, "copy_rich_message_via_user", AsyncMock()) as copy, \
             patch.object(realtime, "prepare_user_rich_message", AsyncMock(side_effect=ValueError("RICH_MESSAGE_UNSUPPORTED"))), \
             patch("sync_worker.realtime.bot_media._realtime_sync_options", return_value={"sender": "user", "include_external_source_header": False}):
            await realtime.sync_rich_post(message(), [{"target_id": -1002}], object(), object())
        copy.assert_not_awaited()
        self.assertIn("RICH_MESSAGE_UNSUPPORTED", log.call_args.args[1])

    async def test_history_reads_rich_content_and_applies_filter_rules(self):
        for mode, settings, rules in [("api", {}, [(1, "drop", "屏蔽词", "", 0, True, 0)]),
                                       ("api", {"sync_text": "0"}, [])]:
            with self.subTest(mode=mode, settings=settings):
                with patch.object(rich_history, "update_state_and_check_skip", AsyncMock(return_value=False)), \
                     patch.object(rich_history.db, "get_all_settings", AsyncMock(return_value=settings)), \
                     patch.object(rich_history.db, "get_all_filter_rules", AsyncMock(return_value=rules)), \
                     patch.object(rich_history.db, "add_msg_log", AsyncMock()), \
                     patch.object(rich_history.mtproto, "get_rich_message", AsyncMock(return_value=object())), \
                     patch.object(rich_history, "raw_rich_message", return_value=sample()), \
                     patch.object(rich_history, "copy_rich_message_via_user", AsyncMock()) as copy:
                    result = await rich_history.copy_unreadable_history_message(
                        mode, object(), -1001, -1002, SimpleNamespace(id=1), chat_id=-1002,
                        force_send=False, safe_delay=0,
                    )
                self.assertEqual(result, "skipped")
                copy.assert_not_awaited()

    async def test_history_unreadable_records_confirmed_id_once(self):
        async def guarded(action):
            return await action()
        guard = SimpleNamespace(owner_user_id=0, send=AsyncMock(side_effect=guarded))
        with patch.object(rich_history, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(rich_history.db, "get_all_settings", AsyncMock(return_value={})), \
             patch.object(rich_history.db, "get_all_filter_rules", AsyncMock(return_value=[(1, "drop", "absent", "", 0, True, 0)])), \
             patch.object(rich_history.mtproto, "get_rich_message", AsyncMock(return_value=object())), \
             patch.object(rich_history, "raw_rich_message", return_value=sample()), \
             patch.object(rich_history, "build_link_rewrite_context", AsyncMock(return_value={})), \
             patch.object(rich_history, "rewrite_rich_links", AsyncMock(return_value=(sample(), 0))), \
             patch.object(rich_history.db, "add_msg_log", AsyncMock()), \
             patch.object(rich_history, "resolve_reply_target", AsyncMock(return_value=7)), \
             patch.object(rich_history, "DeliveryGuard", return_value=guard), \
             patch.object(rich_history, "record_success", AsyncMock()) as record, \
             patch.object(rich_history, "copy_rich_message_via_user", AsyncMock(return_value=SimpleNamespace(message_id=50))) as copy:
            result = await rich_history.copy_unreadable_history_message(
                "api", object(), -1001, -1002, SimpleNamespace(id=1), chat_id=-1002,
                force_send=False, safe_delay=0,
            )
        self.assertEqual(result, "sent_mapped")
        copy.assert_awaited_once()
        record.assert_awaited_once_with(-1001, -1002, 1, 50, force_send=False, owner_user_id=0, sender_identity=None)

    async def test_json_network_exhaustion_stops_instead_of_sending_next_message(self):
        from services.sync_services import SyncNetworkRetryExhaustedError
        async def guarded(action):
            return await action()
        guard = SimpleNamespace(owner_user_id=0, send=AsyncMock(side_effect=guarded), mark_unconfirmed=AsyncMock())
        with patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[])), \
             patch.object(json_import.db, "add_msg_log", AsyncMock()), \
             patch.object(json_import, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(json_import, "resolve_reply_target", AsyncMock(return_value=None)), \
             patch.object(json_import, "rewrite_rich_links", AsyncMock(return_value=(sample(), 0))), \
             patch.object(json_import, "DeliveryGuard", return_value=guard), \
             patch.object(json_import, "send_rich_message", AsyncMock(side_effect=TimeoutError("timeout"))) as send, \
             patch.object(json_import, "record_success", AsyncMock()) as record:
            with self.assertRaises(SyncNetworkRetryExhaustedError):
                await json_import.import_rich_message(
                    {"id": 8, "rich_message": sample()}, bot=object(), source_id=-1001,
                    target_id=-1002, chat_id=-1002, sender="bot", force_send=False,
                    settings={}, link_context={}, json_dir="temp",
                )
        record.assert_not_awaited()
        send.assert_awaited_once()
        guard.mark_unconfirmed.assert_awaited_once()

    async def test_json_inline_media_does_not_ignore_requested_perturbation(self):
        rich = {"blocks": [{"type": "photo", "photo": {"type": "photo", "media": "https://example.com/photo.jpg"}}]}
        with patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[])), \
             patch.object(json_import.db, "add_msg_log", AsyncMock()) as log, \
             patch.object(json_import, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(json_import, "send_rich_message", AsyncMock()) as send:
            result = await json_import.import_rich_message(
                {"id": 8, "rich_message": rich}, bot=object(), source_id=-1001,
                target_id=-1002, chat_id=-1002, sender="bot", force_send=False,
                settings={}, link_context={}, json_dir="temp", hash_perturb=True,
            )
        self.assertEqual(result, "failed")
        send.assert_not_awaited()
        self.assertIn("媒体扰动", log.call_args.args[1])

    async def test_json_rich_file_name_filter_prevents_delivery(self):
        rich = {"blocks": [{"type": "document", "document": {"type": "document", "media": "files/blocked.txt"}}]}
        with patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[(1, "skip_media", "blocked", "", 0, True, 0)])), \
             patch.object(json_import.db, "add_msg_log", AsyncMock()), \
             patch.object(json_import, "_local_media_files", return_value={"files/blocked.txt": Path("temp/files/blocked.txt")}), \
             patch.object(json_import, "send_rich_message", AsyncMock()) as send, \
             patch.object(json_import, "update_state_and_check_skip", AsyncMock()) as update:
            result = await json_import.import_rich_message(
                {"id": 8, "rich_message": rich}, bot=object(), source_id=-1001,
                target_id=-1002, chat_id=-1002, sender="bot", force_send=False,
                settings={}, link_context={}, json_dir="temp",
            )
        self.assertEqual(result, "skipped")
        send.assert_not_awaited()
        update.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
