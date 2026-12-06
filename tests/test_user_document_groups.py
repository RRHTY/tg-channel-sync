"""执行真实 Pyrofork 相册构造路径，检查文件上传的 force_file 与一次发送边界。"""
import mimetypes
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pyrogram import raw
from pyrogram.types import InputMediaDocument, InputMediaVideo
from pyrogram.parser.html import HTML

from sync_worker.json_import import process as json_sync
from sync_worker.runtime.state import DeliveryGuard
from sync_worker.senders.single import dynamic_send
from sync_worker.senders.user_groups import _DocumentAlbumClient, send_user_media_group


SDK_UTILS = "pyrogram.methods.messages.send_media_group.utils"


class UserDocumentGroupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")))
        self.paths = [self.directory / "photo.jpg", self.directory / "video.mp4"]
        for path in self.paths:
            path.write_bytes(b"fixture")
        self.uploads, self.sends = [], []
        self.sent = [SimpleNamespace(id=101), SimpleNamespace(id=102)]
        self.client = SimpleNamespace(
            is_initialized=True,
            save_file=AsyncMock(return_value=raw.types.InputFile(id=1, parts=1, name="file", md5_checksum="")),
            resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()),
            guess_mime_type=lambda name: mimetypes.guess_type(name)[0],
            rnd_id=lambda: 12,
            invoke=AsyncMock(side_effect=self.invoke),
            send_media_group=AsyncMock(), send_document=AsyncMock(return_value=self.sent[0]),
        )
        self.media = [InputMediaDocument(str(self.paths[0]), caption="<b>图片文件</b>"), InputMediaDocument(str(self.paths[1]), caption="视频文件")]
        self.stack.enter_context(patch(f"{SDK_UTILS}.get_reply_to", AsyncMock(return_value=raw.types.InputReplyToMessage(reply_to_msg_id=9))))
        self.stack.enter_context(patch(f"{SDK_UTILS}.parse_text_entities", self.parse_caption))
        self.parse = self.stack.enter_context(patch(f"{SDK_UTILS}.parse_messages", AsyncMock(return_value=self.sent)))

    async def parse_caption(self, client, text, *args):
        return await HTML(None).parse(text)

    async def invoke(self, query, **kwargs):
        if isinstance(query, raw.functions.messages.UploadMedia):
            self.uploads.append(query.media)
            return SimpleNamespace(document=SimpleNamespace(id=len(self.uploads), access_hash=2, file_reference=b"ref"))
        self.sends.append(query)
        if any(not item.force_file for item in self.uploads):
            raise RuntimeError("MEDIA_INVALID: document was inferred as visual media")
        return SimpleNamespace(updates=[], users=[], chats=[])

    async def test_real_sdk_payload_forces_documents_and_keeps_captions_reply_progress(self):
        original_invoke = self.client.invoke
        progress = AsyncMock()
        result = await send_user_media_group(self.client, chat_id=7, media=self.media, reply_to_message_id=9, progress=progress)
        self.assertEqual(result, self.sent)
        self.assertEqual(len(self.uploads), 2)
        self.assertTrue(all(item.force_file for item in self.uploads))
        self.assertTrue(all(all(isinstance(attr, raw.types.DocumentAttributeFilename) for attr in item.attributes) for item in self.uploads))
        rpc = self.sends[0]
        self.assertEqual(len(self.sends), 1)
        self.assertEqual(rpc.reply_to.reply_to_msg_id, 9)
        self.assertEqual([item.message for item in rpc.multi_media], ["图片文件", "视频文件"])
        self.assertTrue(all(isinstance(item.media, raw.types.InputMediaDocument) for item in rpc.multi_media))
        self.assertIs(self.client.invoke, original_invoke)
        self.client.send_media_group.assert_not_awaited()
        self.assertTrue(any(call.kwargs.get("progress") is progress for call in self.client.save_file.await_args_list))

    async def test_adapter_does_not_force_audio_or_video_uploads(self):
        client = SimpleNamespace(invoke=AsyncMock())
        for attributes in (
            [raw.types.DocumentAttributeVideo(duration=1, w=10, h=10)],
            [raw.types.DocumentAttributeAudio(duration=1)],
            [raw.types.DocumentAttributeAnimated()],
        ):
            media = raw.types.InputMediaUploadedDocument(file=object(), mime_type="video/mp4", attributes=attributes)
            await _DocumentAlbumClient(client).invoke(raw.functions.messages.UploadMedia(peer=raw.types.InputPeerSelf(), media=media))
            self.assertIsNone(media.force_file)

    async def test_visual_only_album_uses_original_client(self):
        media = [InputMediaVideo(str(self.paths[1]))]
        await send_user_media_group(self.client, chat_id=7, media=media)
        self.client.send_media_group.assert_awaited_once_with(chat_id=7, media=media)
        self.client.invoke.assert_not_awaited()

    async def test_delivery_guard_caches_parsed_messages_instead_of_raw_updates(self):
        guard = DeliveryGuard(-1001, -1002, [1, 2], owner_user_id=0)
        with patch("database.prepare_message_delivery", AsyncMock()) as prepare:
            for _ in range(2):
                result = await send_user_media_group(guard.wrap_client(self.client), chat_id=7, media=self.media)
                self.assertIs(result, self.sent)
        prepare.assert_awaited_once()
        self.assertEqual(len(self.sends), 1)
        self.parse.assert_awaited_once()

    async def test_send_error_is_propagated_without_repeating_rpc(self):
        async def reject(query, **kwargs):
            if isinstance(query, raw.functions.messages.SendMultiMedia):
                self.sends.append(query)
                raise RuntimeError("MEDIA_INVALID")
            return await self.invoke(query, **kwargs)
        self.client.invoke.side_effect = reject
        with self.assertRaisesRegex(RuntimeError, "MEDIA_INVALID"):
            await send_user_media_group(self.client, chat_id=7, media=self.media)
        self.assertEqual(len(self.sends), 1)
        self.parse.assert_not_awaited()

    async def test_json_document_album_reaches_forced_upload_path(self):
        async def once(factory, **kwargs):
            return await factory()
        group = [{"id": 1}, {"id": 2}]
        entries = [(item, str(path), "document") for item, path in zip(group, self.paths)]
        with patch("telegram_runtime.state.pyro_user_app", self.client), \
             patch.object(json_sync, "_execute_with_retry", once):
            result = await json_sync._send_json_group_via_user(group, 7, ["图片文件", "视频文件"], entries, 9)
        self.assertEqual(result.value, self.sent)
        self.assertTrue(all(item.force_file for item in self.uploads))
        self.assertEqual(len(self.sends), 1)

    async def test_user_single_document_also_preserves_file_type(self):
        async def once(factory, **kwargs):
            return await factory()
        with patch("telegram_runtime.state.pyro_user_app", self.client), \
             patch.object(json_sync, "_execute_with_retry", once):
            await json_sync._send_json_single_via_user(
                7, "document", str(self.paths[1]), "文件", 9,
                json_sync.SharedUploadProgressTracker("上传", 7), "video.mp4",
            )
        self.assertTrue(self.client.send_document.await_args.kwargs["force_document"])
        self.client.send_document.reset_mock()
        with patch("sync_worker.senders.single.bot_pool.is_bot_client", return_value=False):
            await dynamic_send(self.client, "document", 7, str(self.paths[1]), "文件", "HTML")
        self.assertTrue(self.client.send_document.await_args.kwargs["force_document"])
