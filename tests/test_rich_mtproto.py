"""富消息兼容层的线格式与发送回执；不连接 Telegram。"""
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from pyrogram import raw
from pyrogram.raw.all import objects
from sync_worker.rich_messages.mtproto_types import make_rich_type as make, read_rich_type
from sync_worker.rich_messages import mtproto


def rich_text():
    return make("richMessage", blocks=[make("pageBlockHeading1", text=make("textPlain", text="Heading"))], photos=[], documents=[])


class RichProtocolTests(unittest.TestCase):
    def test_only_new_ids_are_registered(self):
        self.assertIs(objects[raw.types.Message.ID], raw.types.Message)
        self.assertIs(objects[raw.types.PageBlockPhoto.ID], raw.types.PageBlockPhoto)
        self.assertIs(objects[raw.functions.messages.SendMessage.ID], raw.functions.messages.SendMessage)
        self.assertEqual(objects[0xBAF39D8B].QUALNAME, "richMessage")

    def test_message_and_nested_rich_blocks_round_trip(self):
        message = make("message", id=12, peer_id=raw.types.PeerChannel(channel_id=10), date=1700000000,
                       message="", post=True, from_rank="admin", rich_message=rich_text())
        decoded = read_rich_type(message.write())
        self.assertEqual(decoded.id, 12)
        self.assertEqual(decoded.from_rank, "admin")
        self.assertTrue(decoded.post)
        self.assertEqual(decoded.rich_message.blocks[0].text.text, "Heading")
        self.assertEqual(decoded.write(), message.write())

    def test_media_spoiler_and_list_fields_are_preserved_locally(self):
        rich = rich_text()
        rich.blocks.append(make("pageBlockPhoto", photo_id=42, spoiler=True,
                                caption=make("pageCaption", text=make("textEmpty"), credit=make("textEmpty"))))
        rich.blocks.append(make("pageBlockOrderedList", start=3, reversed=True, type="a", items=[
            make("pageListOrderedItemText", text=make("textPlain", text="item"), checkbox=True, checked=True, value=4),
        ]))
        decoded = read_rich_type(rich.write())
        self.assertTrue(decoded.blocks[1].spoiler)
        self.assertEqual(decoded.blocks[2].start, 3)
        self.assertTrue(decoded.blocks[2].items[0].checked)
        self.assertEqual(decoded.write(), rich.write())

    def test_html_send_query_round_trip(self):
        query = make("messages.sendMessage", peer=raw.types.InputPeerSelf(), message="", random_id=123,
                     rich_message=mtproto.rich_html("<h1>Title</h1>", skip_entity_detection=True))
        decoded = read_rich_type(query.write())
        self.assertEqual(decoded.rich_message.html, "<h1>Title</h1>")
        self.assertEqual(decoded.random_id, 123)
        self.assertTrue(decoded.rich_message.noautolink)
        self.assertFalse(read_rich_type(mtproto.rich_html("plain").write()).noautolink)

    def test_new_editor_buttons_and_collapsed_quotes_round_trip(self):
        rich = rich_text()
        rich.blocks.extend([
            make("pageBlockBlockquote", collapsed=True, text=make("textPlain", text="quote"), caption=make("textEmpty")),
            make("pageBlockButtonRow", align_center=True, buttons=[
                make("pageButton", text=make("textPlain", text="Open"), type=make("inlineButtonTypeUrl", url="https://example.com")),
            ]),
        ])
        decoded = read_rich_type(rich.write())
        self.assertTrue(decoded.blocks[1].collapsed)
        self.assertTrue(decoded.blocks[2].align_center)
        self.assertEqual(decoded.blocks[2].buttons[0].type.url, "https://example.com")
        self.assertEqual(decoded.write(), rich.write())


class RichTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_unsupported_server_structure_reports_alternative_import_route(self):
        client = SimpleNamespace(
            resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()),
            invoke=AsyncMock(return_value=SimpleNamespace(messages=[
                SimpleNamespace(id=12, media=raw.types.MessageMediaUnsupported()),
            ])),
        )
        with self.assertRaisesRegex(ValueError, "Desktop JSON"):
            await mtproto.get_rich_message(client, "me", 12)

    async def test_read_and_send_native_rich_without_changing_layer(self):
        rich = rich_text()
        client = SimpleNamespace(
            resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()), rnd_id=lambda: 123,
            invoke=AsyncMock(side_effect=[SimpleNamespace(messages=[SimpleNamespace(id=12, rich_message=rich)]),
                                        SimpleNamespace(updates=[raw.types.UpdateMessageID(id=33, random_id=123)])]),
        )
        fetched = await mtproto.get_rich_message(client, "me", 12)
        sent_id = await mtproto.send_rich_message(client, "me", fetched, reply_to_id=10)
        self.assertEqual(sent_id, 33)
        read_query, send_query = [call.args[0] for call in client.invoke.await_args_list]
        self.assertEqual(read_query.ID, 0x501569CF)
        self.assertEqual(send_query.ID, 0xFEF48F62)
        self.assertEqual(send_query.reply_to.reply_to_msg_id, 10)
        self.assertEqual(send_query.rich_message.blocks[0].text.text, "Heading")

    async def test_retry_can_reuse_random_id_and_missing_receipt_is_unconfirmed(self):
        client = SimpleNamespace(resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()),
                                 invoke=AsyncMock(return_value=SimpleNamespace(updates=[])))
        with self.assertRaises(mtproto.UnconfirmedRichSendError):
            await mtproto.send_rich_message(client, "me", rich_text(), random_id=999)
        self.assertEqual(client.invoke.await_args.args[0].random_id, 999)

    async def test_existing_media_reference_needs_no_upload(self):
        reference = raw.types.InputPhoto(id=1, access_hash=2, file_reference=b"ref")
        client = SimpleNamespace(resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()), invoke=AsyncMock(), save_file=AsyncMock())
        files = await mtproto.upload_rich_files(client, "me", [{"id": "cover", "type": "photo", "media": reference}])
        self.assertIs(files[0].photo, reference)
        self.assertEqual(files[0].id, "cover")
        client.invoke.assert_not_awaited()
        client.save_file.assert_not_awaited()

    async def test_local_document_upload_does_not_send_a_chat_message(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp") as folder:
            path = Path(folder) / "file.txt"
            path.write_text("attachment", encoding="utf-8")
            client = SimpleNamespace(
                resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()), save_file=AsyncMock(return_value=object()),
                invoke=AsyncMock(return_value=raw.types.MessageMediaDocument(document=SimpleNamespace(id=1, access_hash=2, file_reference=b"ref"))),
            )
            files = await mtproto.upload_rich_files(client, "me", [{"id": "doc", "type": "document", "media": str(path)}])
        self.assertEqual(files[0].document.id, 1)
        query = client.invoke.await_args.args[0]
        self.assertIsInstance(query, raw.functions.messages.UploadMedia)
        self.assertEqual(query.media.mime_type, "text/plain")
        self.assertTrue(query.media.force_file)

    async def test_local_document_thumbnail_is_uploaded_with_the_document(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp") as folder:
            path, thumbnail = Path(folder) / "file.txt", Path(folder) / "cover.jpg"
            path.write_text("attachment", encoding="utf-8")
            thumbnail.write_bytes(b"thumbnail")
            file_upload, thumb_upload = object(), object()
            client = SimpleNamespace(
                resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()),
                save_file=AsyncMock(side_effect=[file_upload, thumb_upload]),
                invoke=AsyncMock(return_value=raw.types.MessageMediaDocument(document=SimpleNamespace(id=1, access_hash=2, file_reference=b"ref"))),
            )
            await mtproto.upload_rich_files(client, "me", [{"id": "doc", "type": "document", "media": str(path), "thumbnail": str(thumbnail)}])
            self.assertEqual([call.args[0] for call in client.save_file.await_args_list], [str(path), str(thumbnail)])
        self.assertIs(client.invoke.await_args.args[0].media.thumb, thumb_upload)

    async def test_existing_reference_cannot_silently_ignore_custom_thumbnail(self):
        reference = raw.types.InputDocument(id=1, access_hash=2, file_reference=b"ref")
        client = SimpleNamespace(resolve_peer=AsyncMock(return_value=raw.types.InputPeerSelf()), invoke=AsyncMock(), save_file=AsyncMock())
        with self.assertRaisesRegex(ValueError, "本地音视频或文档"):
            await mtproto.upload_rich_files(client, "me", [{"id": "doc", "type": "document", "media": reference, "thumbnail": "cover.jpg"}])
        client.invoke.assert_not_awaited()
        client.save_file.assert_not_awaited()
