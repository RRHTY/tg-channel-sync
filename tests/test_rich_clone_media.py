"""富消息下载重传复用真实 SDK 文件解析，过滤在下载前，临时文件仅活到发送结束。"""
from contextlib import asynccontextmanager
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.types import FSInputFile
from pyrogram import raw
from sync_worker.rich_messages import clone_media, history
from sync_worker.rich_messages.raw_import import raw_rich_message


def fixture():
    photo = raw.types.Photo(id=1, access_hash=2, file_reference=b"qa", date=0, dc_id=1,
                            sizes=[raw.types.PhotoSize(type="x", w=20, h=20, size=12)])
    document = raw.types.Document(id=3, access_hash=4, file_reference=b"qa", date=0, dc_id=1,
                                  mime_type="video/mp4", size=12,
                                  attributes=[raw.types.DocumentAttributeFilename(file_name="original.mp4")],
                                  thumbs=[raw.types.PhotoSize(type="s", w=20, h=20, size=4)])
    rich = {"blocks": [
        {"type": "paragraph", "text": "QA body"},
        {"type": "photo", "photo": {"type": "photo", "media": raw.types.InputPhoto(id=1, access_hash=2, file_reference=b"qa"), "has_spoiler": True}, "caption": {"text": "QA photo", "credit": "QA"}},
        {"type": "video", "video": {"type": "video", "media": raw.types.InputDocument(id=3, access_hash=4, file_reference=b"qa"), "file_name": "original.mp4"}, "caption": {"text": "QA video"}},
    ]}
    return rich, SimpleNamespace(photos=[photo], documents=[document])


async def direct(action, **kwargs):
    return await action()


class RichCloneMediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_bot_clone_downloads_sdk_files_and_cleans_only_its_temp_directory(self):
        rich, source = fixture()
        paths = []
        async def download(file_id, *, file_name):
            self.assertIsInstance(file_id, str)
            path = Path(file_name)
            path.write_bytes(b"QA media")
            paths.append(path)
            return str(path)
        app = SimpleNamespace(download_media=AsyncMock(side_effect=download))
        with patch.object(clone_media, "execute_with_network_retry", AsyncMock(side_effect=direct)):
            async with clone_media.downloaded_rich_media(app, rich, source, 7, sender="bot") as result:
                self.assertEqual(result["blocks"][0], rich["blocks"][0])
                photo, video = result["blocks"][1:]
                self.assertTrue(photo["photo"]["has_spoiler"])
                self.assertEqual(photo["caption"], rich["blocks"][1]["caption"])
                self.assertIsInstance(video["video"]["media"], FSInputFile)
                self.assertEqual(video["video"]["media"].filename, "original.mp4")
                self.assertIsInstance(video["video"]["thumbnail"], FSInputFile)
                self.assertTrue(all(path.is_file() for path in paths))
        self.assertEqual(app.download_media.await_count, 3)
        self.assertTrue(all(not path.exists() for path in paths))
        self.assertIsInstance(rich["blocks"][1]["photo"]["media"], raw.types.InputPhoto)

    async def test_user_clone_passes_local_paths_and_mime_type_to_upload(self):
        rich, source = fixture()
        async def download(file_id, *, file_name):
            Path(file_name).write_bytes(b"QA media")
            return file_name
        app = SimpleNamespace(download_media=AsyncMock(side_effect=download))
        with patch.object(clone_media, "execute_with_network_retry", AsyncMock(side_effect=direct)):
            async with clone_media.downloaded_rich_media(app, rich, source, 8, sender="user") as result:
                media = result["blocks"][2]["video"]
                self.assertTrue(Path(media["media"]).is_file())
                self.assertTrue(Path(media["thumbnail"]).is_file())
                self.assertEqual(media["mime_type"], "video/mp4")
                self.assertEqual(media["file_name"], "original.mp4")

    async def test_filter_rejection_happens_before_any_media_download(self):
        rich, source = fixture()
        with patch.object(history, "update_state_and_check_skip", AsyncMock(return_value=False)), \
             patch.object(history.mtproto, "get_rich_message", AsyncMock(return_value=source)), \
             patch.object(history, "raw_rich_message", return_value=rich), \
             patch.object(history.db, "get_all_settings", AsyncMock(return_value={})), \
             patch.object(history.db, "get_all_filter_rules", AsyncMock(return_value=[(1, "drop", "QA body", "", 0, True, 0)])), \
             patch.object(history.db, "add_msg_log", AsyncMock()), \
             patch.object(history, "downloaded_rich_media", side_effect=AssertionError("must not download")) as download:
            result = await history.copy_unreadable_history_message(
                "clone", object(), -1001, -1002, SimpleNamespace(id=8), chat_id=-1002,
                sender="bot", force_send=False, safe_delay=0,
            )
        self.assertEqual(result, "skipped")
        download.assert_not_called()

    async def test_failed_download_cleans_partial_files(self):
        rich, source = fixture()
        paths = []
        async def download(file_id, *, file_name):
            path = Path(file_name)
            path.write_bytes(b"partial")
            paths.append(path)
            raise ValueError("download failed")
        app = SimpleNamespace(download_media=AsyncMock(side_effect=download))
        with patch.object(clone_media, "execute_with_network_retry", AsyncMock(side_effect=direct)):
            with self.assertRaisesRegex(ValueError, "download failed"):
                async with clone_media.downloaded_rich_media(app, rich, source, 9, sender="bot"):
                    self.fail("failed download must not send")
        self.assertTrue(all(not path.exists() for path in paths))

    async def test_stop_closes_download_file_before_windows_directory_cleanup(self):
        rich, source = fixture()
        ready = asyncio.Event()
        paths = []
        async def download(file_id, *, file_name):
            path = Path(file_name)
            paths.append(path)
            with path.open("wb") as handle:
                handle.write(b"partial")
                ready.set()
                await asyncio.Event().wait()
        app = SimpleNamespace(download_media=download)
        async def run():
            async with clone_media.downloaded_rich_media(app, rich, source, 10, sender="bot"):
                self.fail("stopped download must not send")
        with patch.dict(clone_media.sync_state, {"stop_requested": False}):
            task = asyncio.create_task(run())
            await ready.wait()
            clone_media.sync_state["stop_requested"] = True
            with self.assertRaisesRegex(Exception, "STOP_REQUESTED"):
                await task
        self.assertTrue(all(not path.exists() and not path.parent.exists() for path in paths))
