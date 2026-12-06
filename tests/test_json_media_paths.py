"""导出文件不能借媒体、缩略图或富消息引用读取导出目录外的文件。"""
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sync_worker.core.media import resolve_json_media
from sync_worker.rich_messages.desktop_media import convert_media
from sync_worker.rich_messages.json_import import _local_media_files
from sync_worker.rich_messages import json_import


class JsonMediaPathTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.export = self.root / 'export'
        self.export.mkdir()
        (self.root / 'private.txt').write_text('fake private fixture', encoding='utf-8')
        (self.export / 'photo.jpg').write_bytes(b'fixture')

    def test_regular_media_rejects_escape_for_every_supported_field(self):
        for field in ('photo', 'video', 'audio', 'voice', 'file'):
            for value in ('../private.txt', '..\\private.txt', str(self.root / 'private.txt'),
                          'C:\\private.txt', 'C:private.txt', '\\\\server\\share\\file',
                          'file:///private.txt', 'photo.jpg:stream'):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    resolve_json_media({field: value}, str(self.export))

    def test_regular_media_preserves_relative_files_and_missing_file_handling(self):
        for name in ('photo.jpg', './photo.jpg', 'missing.jpg'):
            path, kind, _ = resolve_json_media({'photo': name}, str(self.export))
            self.assertEqual(Path(path).resolve(), (self.export / name).resolve())
            self.assertEqual(kind, 'photo')

    def test_desktop_media_and_thumbnail_cannot_escape(self):
        for node in ({'type': 'file', 'file': '../private.txt'},
                     {'type': 'file', 'file': 'photo.jpg', 'thumbnail': '../private.txt'}):
            with self.subTest(node=node), self.assertRaises(ValueError):
                convert_media(node, self.export)

    def test_rich_media_and_thumbnail_cannot_escape_or_reference_server_files(self):
        for key in ('media', 'thumbnail'):
            for value in ('../private.txt', str(self.root / 'private.txt'),
                          'file:///etc/passwd', 'attach://unknown'):
                rich = {'blocks': [{'type': 'document', 'document': {
                    'type': 'document', 'media': 'photo.jpg', key: value}}]}
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    _local_media_files(rich, self.export)

    def test_rich_files_keep_url_and_file_id_support(self):
        rich = {'blocks': [{'type': 'document', 'document': {'type': 'document', 'media': media}}
                           for media in ('photo.jpg', 'https://example.com/photo.jpg', 'BQACAgIAAxkBAAI_fileid')]}
        self.assertEqual(_local_media_files(rich, self.export), {'photo.jpg': self.export / 'photo.jpg'})

    def test_untyped_and_received_rich_attachments_are_checked(self):
        for media in ({'media': '../private.txt'}, {'file_id': '../private.txt'},
                      [{'file_id': '../private.txt'}]):
            with self.subTest(media=media), self.assertRaises(ValueError):
                _local_media_files({'blocks': [{'type': 'document', 'document': media}]}, self.export)

    def test_non_string_attachment_references_are_rejected(self):
        for key in ('media', 'file_id', 'thumbnail'):
            for value in (123, True, {}, []):
                media = {key: value} if key == 'file_id' else {'media': 'photo.jpg', key: value}
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    _local_media_files({'blocks': [{'type': 'document', 'document': media}]}, self.export)
        with self.assertRaises(ValueError):
            _local_media_files({'blocks': [{'type': 'document', 'document': {'media': None}}]}, self.export)

    def test_received_thumbnail_metadata_is_not_used_as_an_upload_reference(self):
        rich = {'blocks': [{'type': 'document', 'document': {'file_id': 'BQACAgIAAxkBAAI_fileid',
                'thumbnail': {'file_id': 'AgACAg_fileid', 'width': 50, 'height': 50}}}]}
        self.assertEqual(_local_media_files(rich, self.export), {})

    def test_symlink_outside_export_is_rejected(self):
        link = self.export / 'linked.txt'
        try:
            link.symlink_to(self.root / 'private.txt')
        except OSError:
            self.skipTest('当前系统未允许创建符号链接')
        with self.assertRaises(ValueError):
            resolve_json_media({'file': 'linked.txt'}, str(self.export))

    def test_path_checks_do_not_read_media_contents(self):
        with patch.object(Path, 'open', side_effect=AssertionError('不允许读取文件内容做校验')):
            path, _, _ = resolve_json_media({'photo': 'photo.jpg'}, str(self.export))
        self.assertEqual(Path(path), self.export / 'photo.jpg')


class UserImportReferenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_remote_file_id_stays_remote_for_user_sender(self):
        from pyrogram import raw
        from pyrogram.file_id import FileId, FileType
        file_id = FileId(file_type=FileType.DOCUMENT, dc_id=2, media_id=123,
                         access_hash=456, file_reference=b'reference').encode()
        rich = {'blocks': [{'type': 'document', 'document': {'file_id': file_id}}]}
        with ExitStack() as stack:
            stack.enter_context(patch.object(json_import.db, 'get_all_filter_rules', AsyncMock(return_value=[])))
            stack.enter_context(patch.object(json_import.db, 'add_msg_log', AsyncMock()))
            stack.enter_context(patch.object(json_import, 'update_state_and_check_skip', AsyncMock(return_value=False)))
            stack.enter_context(patch.object(json_import, 'rewrite_rich_links', AsyncMock(side_effect=lambda rich, *_: (rich, 0))))
            stack.enter_context(patch.object(json_import, 'resolve_reply_target', AsyncMock(return_value=None)))
            prepare = stack.enter_context(patch.object(json_import, 'prepare_user_rich_message', AsyncMock(side_effect=ValueError('stop after preparation'))))
            await json_import.import_rich_message(
                {'id': 1, 'rich_message': rich}, bot=object(), source_id=-1001, target_id=-1002,
                chat_id=-1002, sender='user', force_send=False, settings={}, link_context={},
                json_dir=str(Path(__file__).parent / 'fixtures'), user=SimpleNamespace())
        reference = prepare.await_args.args[2]['blocks'][0]['document']['media']
        self.assertIsInstance(reference, raw.types.InputDocument)
        self.assertEqual(reference.id, 123)

    async def test_bare_reference_cannot_upload_working_directory_file(self):
        # VERSION 确实存在于工作目录；媒体标识必须按 Telegram file_id 解析，不得据此读本地文件。
        with ExitStack() as stack:
            stack.enter_context(patch.object(json_import.db, 'get_all_filter_rules', AsyncMock(return_value=[])))
            stack.enter_context(patch.object(json_import.db, 'add_msg_log', AsyncMock()))
            stack.enter_context(patch.object(json_import, 'update_state_and_check_skip', AsyncMock(return_value=False)))
            stack.enter_context(patch.object(json_import, 'rewrite_rich_links', AsyncMock(side_effect=lambda rich, *_: (rich, 0))))
            stack.enter_context(patch.object(json_import, 'resolve_reply_target', AsyncMock(return_value=None)))
            prepare = stack.enter_context(patch.object(json_import, 'prepare_user_rich_message', AsyncMock()))
            for media in ({'media': 'VERSION'}, {'file_id': 'VERSION'},
                          {'media': 'https://example.com/photo', 'thumbnail': 'VERSION'},
                          {'media': 123}, {'file_id': 123}, {'media': True}, {'media': None}):
                with self.subTest(media=media):
                    result = await json_import.import_rich_message(
                        {'id': 1, 'rich_message': {'blocks': [{'type': 'document', 'document': media}]}},
                        bot=object(), source_id=-1001, target_id=-1002, chat_id=-1002,
                        sender='user', force_send=False, settings={}, link_context={},
                        json_dir=str(Path(__file__).parent / 'fixtures'), user=SimpleNamespace())
                    self.assertEqual(result, 'failed')
                    prepare.assert_not_awaited()
