"""用实际 Pyrofork HTML 解析器验证发送格式，避免只核对中间 HTML 字符串。"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pyrogram.parser.html import HTML

from sync_worker.core.text import build_json_text, normalize_bot_html, normalize_pyro_html
from sync_worker.json_import import process as json_sync
from sync_worker.senders.groups import build_user_media_group


def sample_html():
    return build_json_text({"text": [
        {"type": "spoiler", "text": "隐藏内容"}, "\n",
        {"type": "pre", "text": 'print("hello")\nprint(2)', "language": "python"},
    ]})


async def execute_once(factory, **kwargs):
    return await factory()


class HtmlSenderCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def assert_formatted(self, markup):
        parsed = await HTML(None).parse(markup)
        entities = parsed["entities"] or []
        self.assertEqual(parsed["message"], '隐藏内容\nprint("hello")\nprint(2)')
        self.assertEqual([type(item).__name__ for item in entities], ["MessageEntitySpoiler", "MessageEntityPre"])
        self.assertEqual(entities[1].language, "python")

    async def test_json_html_keeps_spoiler_and_code_language_in_pyrofork(self):
        await self.assert_formatted(normalize_pyro_html(sample_html()))

    async def test_native_pyrofork_code_language_round_trips_through_bot_html(self):
        native = '<spoiler>隐藏内容</spoiler>\n<pre language="python">print(&quot;hello&quot;)\nprint(2)</pre>'
        bot_html = normalize_bot_html(native)
        self.assertEqual(bot_html, sample_html())
        await self.assert_formatted(normalize_pyro_html(bot_html))

    async def test_normalization_leaves_inline_code_and_plain_pre_unchanged(self):
        markup = '<code>&lt;pre language="python"&gt;</code>\n<pre>plain\ncode</pre>'
        self.assertEqual(normalize_bot_html(markup), markup)
        self.assertEqual(normalize_pyro_html(markup), markup)
        parsed = await HTML(None).parse(markup)
        self.assertEqual([type(item).__name__ for item in parsed["entities"]], ["MessageEntityCode", "MessageEntityPre"])
        self.assertEqual(parsed["entities"][1].language, "")

    async def test_normalization_is_idempotent_for_both_senders(self):
        for normalize in (normalize_bot_html, normalize_pyro_html):
            normalized = normalize(sample_html())
            self.assertEqual(normalize(normalized), normalized)

    async def test_user_media_group_captions_keep_code_language(self):
        media = build_user_media_group([({"id": 1}, "photo.jpg", "photo")], [sample_html()], {})
        await self.assert_formatted(media[0].caption)

    async def test_json_user_text_normalizes_before_actual_parser(self):
        app = SimpleNamespace(is_initialized=True, send_message=AsyncMock(return_value=SimpleNamespace(id=7)))
        with patch("telegram_runtime.state.pyro_user_app", app), \
             patch.object(json_sync, "_execute_with_retry", execute_once):
            await json_sync._send_json_text_via_user(-100456, sample_html(), 12)
        kwargs = app.send_message.await_args.kwargs
        self.assertEqual(kwargs["reply_to_message_id"], 12)
        await self.assert_formatted(kwargs["text"])

    async def test_json_user_photo_caption_normalizes_before_actual_parser(self):
        app = SimpleNamespace(is_initialized=True, send_photo=AsyncMock(return_value=SimpleNamespace(id=8)), send_document=AsyncMock())
        with patch("telegram_runtime.state.pyro_user_app", app), \
             patch.object(json_sync, "_execute_with_retry", execute_once), \
             patch.object(json_sync.os.path, "getsize", return_value=3):
            await json_sync._send_json_single_via_user(
                -100456, "photo", "photo.jpg", sample_html(), 12,
                json_sync.SharedUploadProgressTracker("上传中", 3), "photo.jpg", True,
            )
        kwargs = app.send_photo.await_args.kwargs
        self.assertEqual(kwargs["reply_to_message_id"], 12)
        self.assertTrue(kwargs["has_spoiler"])
        await self.assert_formatted(kwargs["caption"])

    async def test_pre_split_bot_fallback_text_keeps_language_in_every_part(self):
        # Bot 回退到账号时已切成 HTML 片段，每段都必须在发送边界转换。
        content = "x" * 9000
        markup = build_json_text({"text": [{"type": "pre", "text": content, "language": "python"}]})
        parts = json_sync._split_json_text_for_send(markup)
        app = SimpleNamespace(is_initialized=True, send_message=AsyncMock(return_value=SimpleNamespace(id=9)))
        with patch("telegram_runtime.state.pyro_user_app", app), \
             patch.object(json_sync, "_execute_with_retry", execute_once):
            await json_sync._send_json_text_parts_via_user(-100456, parts, 12)
        self.assertGreater(len(app.send_message.await_args_list), 1)
        decoded = []
        for index, call in enumerate(app.send_message.await_args_list):
            parsed = await HTML(None).parse(call.kwargs["text"])
            decoded.append(parsed["message"])
            self.assertEqual(len(parsed["entities"]), 1)
            self.assertEqual(parsed["entities"][0].language, "python")
            self.assertEqual(call.kwargs.get("reply_to_message_id"), 12 if index == 0 else None)
        self.assertEqual("".join(decoded), content)
