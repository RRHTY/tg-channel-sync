"""账号富消息入口：重试幂等、未知回执和真实结构过滤的边界。"""
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from sync_worker.rich_messages import json_import, history, realtime
from sync_worker.rich_messages.user_copy import UnconfirmedRichCopyError


RICH = {"blocks": [{"type": "paragraph", "text": "QA original"}]}


class UserRichRoutesTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_uses_recorded_user_even_when_current_default_sender_is_bot(self):
        user, bot, payload = object(), AsyncMock(), object()
        msg = SimpleNamespace(chat=SimpleNamespace(id=-1001), message_id=8)
        with patch.object(realtime, "prepare_rich_message", AsyncMock(return_value=RICH)), \
             patch.object(realtime.db, "add_msg_log", AsyncMock()), \
             patch.object(realtime, "build_link_rewrite_context", AsyncMock(return_value={})), \
             patch.object(realtime, "rewrite_rich_links", AsyncMock(return_value=(RICH, 0))), \
             patch.object(realtime, "resolve_message_editor", AsyncMock(return_value=(user, True))) as resolve, \
             patch.object(realtime, "prepare_user_rich_message", AsyncMock(return_value=payload)), \
             patch.object(realtime.mtproto, "edit_rich_message", AsyncMock()) as edit, \
             patch("sync_worker.realtime.bot_media._realtime_sync_options", return_value={"sender": "bot", "include_external_source_header": False}):
            await realtime.sync_rich_edit(msg, [(-123, 55, "channel")], bot, user)
        resolve.assert_awaited_once_with(-1001, 8, -123, 55, "channel", bot, user)
        edit.assert_awaited_once_with(user, -123, 55, payload)
        bot.assert_not_called()

    async def test_bot_timeout_is_never_retried_even_without_a_message_id(self):
        from sync_worker.rich_messages.bot_delivery import send_bot_once, UnconfirmedBotRichError
        send = AsyncMock(side_effect=TimeoutError())
        with self.assertRaises(UnconfirmedBotRichError):
            await send_bot_once(send)
        send.assert_awaited_once()

    async def test_history_partial_inline_tree_fetches_full_message_before_conversion(self):
        partial = SimpleNamespace(part=True)
        complete = object()
        with patch.object(history, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(history.mtproto, "get_rich_message", AsyncMock(return_value=complete)) as get, \
             patch.object(history, "raw_rich_message", return_value=RICH) as convert, \
             patch.object(history.db, "get_all_settings", AsyncMock(return_value={"sync_text": "0"})), \
             patch.object(history.db, "get_all_filter_rules", AsyncMock(return_value=[])), \
             patch.object(history.db, "add_msg_log", AsyncMock()):
            result = await history.copy_unreadable_history_message(
                "api", object(), -1001, -1002, SimpleNamespace(id=8, raw=SimpleNamespace(rich_message=partial)),
                chat_id=-1002, force_send=False, safe_delay=0,
            )
        get.assert_awaited_once()
        convert.assert_called_once_with(complete)
        self.assertEqual(result, "skipped")

    async def test_json_user_retry_reuses_random_id_and_records_once(self):
        async def attempt(action, **kwargs):
            try:
                return await action()
            except TimeoutError:
                return await action()
        async def direct(action):
            return await action()
        user = SimpleNamespace(rnd_id=Mock(return_value=123), me=SimpleNamespace(id=123, is_bot=False))
        guard = SimpleNamespace(owner_user_id=0, send=AsyncMock(side_effect=direct))
        with ExitStack() as stack:
            for name, value in {
                "update_state_and_check_skip": AsyncMock(return_value=False),
                "rewrite_rich_links": AsyncMock(return_value=(RICH, 0)),
                "resolve_reply_target": AsyncMock(return_value=7),
                "prepare_user_rich_message": AsyncMock(return_value="prepared"),
                "execute_with_network_retry": AsyncMock(side_effect=attempt),
                "DeliveryGuard": Mock(return_value=guard),
            }.items():
                stack.enter_context(patch.object(json_import, name, value))
            stack.enter_context(patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[])))
            stack.enter_context(patch.object(json_import.db, "add_msg_log", AsyncMock()))
            send = stack.enter_context(patch.object(json_import, "send_user_rich_message", AsyncMock(side_effect=[TimeoutError("timeout"), SimpleNamespace(message_id=55)])))
            record = stack.enter_context(patch.object(json_import, "record_success", AsyncMock()))
            result = await json_import.import_rich_message(
                {"id": 8, "rich_message": RICH}, bot=object(), user=user, source_id=-1001,
                target_id=-1, chat_id=42, sender="user", force_send=False, settings={}, link_context={}, json_dir="temp",
            )
        self.assertEqual(result, "sent_mapped")
        self.assertEqual(send.await_count, 2)
        self.assertEqual([call.kwargs["random_id"] for call in send.call_args_list], [123, 123])
        user.rnd_id.assert_called_once()
        record.assert_awaited_once_with(-1001, -1, 8, 55, force_send=False, owner_user_id=0, sender_identity="user:123")

    async def test_json_user_missing_receipt_is_marked_unconfirmed(self):
        async def direct(action, **kwargs):
            return await action()
        guard = SimpleNamespace(owner_user_id=0, send=AsyncMock(side_effect=direct), mark_unconfirmed=AsyncMock())
        with ExitStack() as stack:
            for name, value in {
                "update_state_and_check_skip": AsyncMock(return_value=False),
                "rewrite_rich_links": AsyncMock(return_value=(RICH, 0)),
                "resolve_reply_target": AsyncMock(return_value=None),
                "prepare_user_rich_message": AsyncMock(return_value="prepared"),
                "execute_with_network_retry": AsyncMock(side_effect=direct),
                "DeliveryGuard": Mock(return_value=guard),
                "send_user_rich_message": AsyncMock(side_effect=UnconfirmedRichCopyError("no receipt")),
            }.items():
                stack.enter_context(patch.object(json_import, name, value))
            stack.enter_context(patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[])))
            stack.enter_context(patch.object(json_import.db, "add_msg_log", AsyncMock()))
            record = stack.enter_context(patch.object(json_import, "record_success", AsyncMock()))
            result = await json_import.import_rich_message(
                {"id": 8, "rich_message": RICH}, bot=object(), user=SimpleNamespace(rnd_id=lambda: 123),
                source_id=-1001, target_id=-1002, chat_id=-1002, sender="user", force_send=False,
                settings={}, link_context={}, json_dir="temp",
            )
        self.assertEqual(result, "sent_unmapped")
        guard.mark_unconfirmed.assert_awaited_once_with("no receipt")
        record.assert_not_awaited()

    async def test_history_unknown_non_rich_message_is_not_copied(self):
        with patch.object(history, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(history.mtproto, "get_rich_message", AsyncMock(side_effect=ValueError("没有富消息结构"))), \
             patch.object(history.db, "add_msg_log", AsyncMock()), \
             patch.object(history, "copy_rich_message_via_user", AsyncMock()) as copy:
            result = await history.copy_unreadable_history_message(
                "api", object(), -1001, -1002, SimpleNamespace(id=8), chat_id=-1002,
                force_send=False, safe_delay=0,
            )
        self.assertEqual(result, "failed")
        copy.assert_not_awaited()

    async def test_history_replacement_uses_structured_sender_instead_of_original_copy(self):
        changed = {"blocks": [{"type": "paragraph", "text": "QA edited"}]}
        with patch.object(history, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(history.mtproto, "get_rich_message", AsyncMock(return_value=object())), \
             patch.object(history, "raw_rich_message", return_value=RICH), \
             patch.object(history.db, "get_all_settings", AsyncMock(return_value={})), \
             patch.object(history.db, "get_all_filter_rules", AsyncMock(return_value=[(1, "replace", "original", "edited", 0, True, 0)])), \
             patch.object(history.db, "add_msg_log", AsyncMock()), \
             patch.object(history, "build_link_rewrite_context", AsyncMock(return_value={})), \
             patch.object(history, "rewrite_rich_links", AsyncMock(return_value=(changed, 0))), \
             patch.object(history, "resolve_reply_target", AsyncMock(return_value=None)), \
             patch.object(history, "prepare_user_rich_message", AsyncMock(side_effect=ValueError("RICH_MESSAGE_UNSUPPORTED"))) as prepare, \
             patch.object(history, "copy_rich_message_via_user", AsyncMock()) as copy:
            result = await history.copy_unreadable_history_message(
                "api", object(), -1001, -1002, SimpleNamespace(id=8), chat_id=-1002,
                force_send=False, safe_delay=0,
            )
        self.assertEqual(result, "failed")
        self.assertEqual(prepare.call_args.args[2], changed)
        copy.assert_not_awaited()
