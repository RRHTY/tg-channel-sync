"""使用官方 Desktop JSON writer 字段构造的测试数据，正文与附件均为本地 QA 数据。"""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.types import FSInputFile
from sync_worker.rich_messages import json_import
from sync_worker.rich_messages.content import filter_rich_message, rich_plain_text, rich_type_allowed, walk_objects
from sync_worker.rich_messages.desktop_import import normalize_import_rich_message
from sync_worker.rich_messages.desktop_text import convert_text, convert_button


FIXTURE = Path(__file__).parent / "fixtures" / "desktop_rich_export.json"


def exported_messages():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"]


def prepare_media(folder):
    for name in ("photo.jpg", "video-audio.mp4", "animation.mp4", "audio.mp3", "voice.ogg", "document.txt"):
        path = Path(folder) / "media" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"QA fixture; mocked sends do not decode media")


class DesktopRichConversionTests(unittest.TestCase):
    def test_nested_editor_blocks_keep_structure(self):
        source = exported_messages()[0]["rich_message"]
        rich = normalize_import_rich_message(source, "temp")
        blocks = rich["blocks"]
        self.assertEqual(blocks[0], {"type": "heading", "text": "QA1206 Desktop rich structure", "size": 1})
        self.assertEqual(blocks[1]["text"][1], {"type": "bold", "text": {"type": "italic", "text": "nested"}})
        self.assertEqual(blocks[3]["cells"][1][0]["colspan"], 2)
        self.assertNotIn("text", blocks[3]["cells"][1][1])
        self.assertEqual([item["value"] for item in blocks[4]["items"]], [3, 2, 1])
        self.assertEqual(blocks[4]["items"][0]["type"], "I")
        self.assertTrue(blocks[4]["items"][2]["is_checked"])
        self.assertTrue(blocks[5]["items"][0]["has_checkbox"])
        self.assertEqual(blocks[6]["type"], "pre")
        self.assertEqual(blocks[6]["language"], "python")
        self.assertEqual(blocks[7]["blocks"][0]["text"], "Nested quote")
        self.assertEqual(blocks[8]["type"], "pullquote")
        self.assertTrue(blocks[9]["is_open"])
        self.assertFalse(blocks[9]["blocks"][1]["is_open"])
        self.assertEqual(source, exported_messages()[0]["rich_message"])

    def test_media_captions_and_collections_keep_input_media_types(self):
        with tempfile.TemporaryDirectory(dir="temp") as folder:
            prepare_media(folder)
            media = normalize_import_rich_message(exported_messages()[1]["rich_message"], folder)
            self.assertEqual([b["type"] for b in media["blocks"]], ["photo", "video", "animation", "audio", "voice_note", "document"])
            self.assertTrue(media["blocks"][0]["photo"]["has_spoiler"])
            self.assertEqual(media["blocks"][3]["audio"]["title"], "QA audio")
            self.assertEqual(media["blocks"][5]["caption"]["credit"], "QA local fixture")
            renamed = deepcopy(exported_messages()[1]["rich_message"])
            renamed["blocks"][-1]["file_name"] = "original-name.txt"
            self.assertTrue(filter_rich_message(normalize_import_rich_message(renamed, folder), [(1, "skip_media", "original-name", "", 0, True, 0)])[0])
            extra = normalize_import_rich_message(exported_messages()[2]["rich_message"], folder)
        self.assertEqual(extra["blocks"][1]["text"][3]["type"], "anchor_link")
        self.assertEqual(extra["blocks"][3]["location"], {"latitude": 0.0, "longitude": 0.0})
        self.assertEqual(extra["blocks"][4]["buttons"][1]["copy_text"], {"text": "QA1206"})
        self.assertNotIn("style", extra["blocks"][4]["buttons"][1])
        self.assertEqual(extra["blocks"][5]["blocks"][1]["type"], "video")

    def test_format_detection_preserves_bot_api_and_rejects_incomplete_exports(self):
        bot = {"is_rtl": True, "blocks": [{"type": "paragraph", "text": "bot"}]}
        self.assertEqual(normalize_import_rich_message(bot, "temp"), bot)
        desktop = {"rtl": True, "part": False, "blocks": []}
        self.assertEqual(normalize_import_rich_message(desktop, "temp"), {"is_rtl": True, "blocks": []})
        desktop["part"] = True
        with self.assertRaisesRegex(ValueError, "片段"):
            normalize_import_rich_message(desktop, "temp")

    def test_unknown_or_unexported_content_is_never_flattened(self):
        for block in [{"type": "thinking"}, {"type": "future_block"}, {"type": "embed"},
                      {"type": "paragraph", "text": {"type": "inline_image", "document_id": "1"}},
                      {"type": "photo", "photo_skip_reason": "file_size"}]:
            with self.subTest(block=block), self.assertRaises(ValueError):
                normalize_import_rich_message({"rtl": False, "part": False, "blocks": [block]}, "temp")

    def test_supported_inline_entities_and_buttons(self):
        plain = {"type": "plain", "text": "label"}
        self.assertEqual(convert_text({"type": "custom_emoji", "document_id": "123", "text": "x"}),
                         {"type": "custom_emoji", "custom_emoji_id": "123", "alternative_text": "x"})
        self.assertEqual(convert_text({"type": "formatted_date", "text": plain, "date_unixtime": "1700000000", "relative": True})["date_time_format"], "r")
        self.assertEqual(convert_button({"text": plain, "button": {"type": "callback", "requires_password": False, "dataBase64": "cWE"}})["callback_data"], "qa")
        self.assertEqual(convert_button({"text": plain, "button": {"type": "switch_inline_same", "query": "qa"}})["switch_inline_query_current_chat"], "qa")
        with self.assertRaisesRegex(ValueError, "callback_with_password"):
            convert_button({"text": plain, "button": {"type": "callback_with_password"}})

    def test_normalized_content_obeys_filters_before_delivery(self):
        rich = normalize_import_rich_message(exported_messages()[0]["rich_message"], "temp")
        dropped, result = filter_rich_message(rich, [(1, "replace", "nested", "edited", 0, True, 0)])
        self.assertFalse(dropped)
        self.assertIn("edited", rich_plain_text(result))
        self.assertEqual(result["blocks"][1]["text"][1]["text"]["text"], "edited")
        self.assertTrue(filter_rich_message(rich, [(1, "drop", "Nested content", "", 0, True, 0)])[0])
        self.assertFalse(rich_type_allowed(rich, {"sync_text": "0"}))


class DesktopRichDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_json_entry_uploads_each_desktop_attachment_and_records_receipt(self):
        async def run(action, **kwargs):
            return await action()
        guard = SimpleNamespace(owner_user_id=0, send=AsyncMock(side_effect=run))
        async def unchanged(rich, *args):
            return rich, 0
        with tempfile.TemporaryDirectory(dir="temp") as folder:
            prepare_media(folder)
            with patch.object(json_import.db, "get_all_filter_rules", AsyncMock(return_value=[])), \
                 patch.object(json_import.db, "add_msg_log", AsyncMock()), \
                 patch.object(json_import, "update_state_and_check_skip", AsyncMock(return_value=False)), \
                 patch.object(json_import, "resolve_reply_target", AsyncMock(return_value=None)), \
                 patch.object(json_import, "rewrite_rich_links", AsyncMock(side_effect=unchanged)), \
                 patch.object(json_import, "DeliveryGuard", return_value=guard), \
                 patch.object(json_import, "execute_with_network_retry", AsyncMock(side_effect=run)), \
                 patch.object(json_import, "send_rich_message", AsyncMock(return_value=SimpleNamespace(message_id=55))) as send, \
                 patch.object(json_import, "record_success", AsyncMock()) as record:
                result = await json_import.import_rich_message(
                    exported_messages()[1], bot=object(), source_id=-1001, target_id=-1002,
                    chat_id=-1002, sender="bot", force_send=False, settings={}, link_context={}, json_dir=folder,
                )
        self.assertEqual(result, "sent_mapped")
        outgoing = send.call_args.args[2]
        uploads = [obj["media"] for obj in walk_objects(outgoing) if "media" in obj]
        self.assertEqual(len(uploads), 6)
        self.assertTrue(all(isinstance(value, FSInputFile) for value in uploads))
        record.assert_awaited_once_with(-1001, -1002, 80102, 55, force_send=False, owner_user_id=0, sender_identity=None)

    async def test_unsupported_export_is_failed_with_no_delivery_or_success_record(self):
        msg = deepcopy(exported_messages()[0])
        msg["rich_message"]["blocks"].append({"type": "future_block"})
        with patch.object(json_import.db, "add_msg_log", AsyncMock()) as log, \
             patch.object(json_import, "send_rich_message", AsyncMock()) as send, \
             patch.object(json_import, "record_success", AsyncMock()) as record:
            result = await json_import.import_rich_message(
                msg, bot=object(), source_id=-1001, target_id=-1002, chat_id=-1002,
                sender="bot", force_send=False, settings={}, link_context={}, json_dir="temp",
            )
        self.assertEqual(result, "failed")
        self.assertIn("future_block", log.call_args.args[1])
        send.assert_not_awaited()
        record.assert_not_awaited()
