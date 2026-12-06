"""消息链接只能改写到支持深链接的目标，基础群保留来源链接。"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services import sync_services


class LinkTargetTests(unittest.IsolatedAsyncioTestCase):
    async def test_basic_group_private_and_saved_targets_keep_source_links(self):
        for target_id in (-5230746126, 123456789, sync_services.SAVED_MESSAGES_TARGET_ID):
            with self.subTest(target_id=target_id):
                bot = SimpleNamespace(get_chat=AsyncMock())
                context = await sync_services.build_link_rewrite_context(bot, -100123, target_id)
                self.assertIsNone(context)
                bot.get_chat.assert_not_awaited()

    async def test_basic_group_type_wins_over_numeric_prefix(self):
        bot = SimpleNamespace(get_chat=AsyncMock(side_effect=[
            SimpleNamespace(type="channel", username="source"),
            SimpleNamespace(type="group", username=None),
        ]))
        with sync_services.link_rewrite_session():
            context = await sync_services.build_link_rewrite_context(bot, -100123, -1009876543)
        self.assertIsNone(context)

    async def test_existing_basic_group_context_does_not_create_invalid_links(self):
        original = 'see https://t.me/source/12 and <a href="https://t.me/c/123/12">引用</a>'
        context = {"target_id": -5230746126, "source_username": "source", "target_username": None}
        with patch.object(sync_services.db, "get_target_msg_id", AsyncMock(return_value=1259)) as mapping:
            rewritten, count = await sync_services.rewrite_message_links(original, -100123, context)
        self.assertEqual(rewritten, original)
        self.assertEqual(count, 0)
        mapping.assert_not_awaited()

    async def test_channels_and_supergroups_still_rewrite_confirmed_messages(self):
        for chat_type, username in (("channel", "target"), ("supergroup", None)):
            with self.subTest(chat_type=chat_type):
                bot = SimpleNamespace(get_chat=AsyncMock(side_effect=[
                    SimpleNamespace(type="channel", username="source"),
                    SimpleNamespace(type=chat_type, username=username),
                ]))
                with sync_services.link_rewrite_session():
                    context = await sync_services.build_link_rewrite_context(bot, -100123, -100456)
                with patch.object(sync_services.db, "get_target_msg_id", AsyncMock(return_value=88)):
                    rewritten, count = await sync_services.rewrite_message_links(
                        "https://t.me/source/12 https://t.me/c/123/12", -100123, context,
                    )
                public_link = "https://t.me/target/88" if username else "https://t.me/c/456/88"
                self.assertEqual(rewritten, f"{public_link} https://t.me/c/456/88")
                self.assertEqual(count, 2)
