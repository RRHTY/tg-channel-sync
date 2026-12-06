"""验证单次解析跨入口复用，及慢速文件元数据扫描期间仍可响应停止请求。"""
import asyncio
import threading
import unittest
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from sync_worker.clone import process as history
from sync_worker.json_import import process as importer


class ImportPreparationTests(unittest.IsolatedAsyncioTestCase):
    async def test_master_passes_snapshot_without_reopening_export(self):
        data = {'id': 42, 'type': 'public_channel', 'messages': []}
        with ExitStack() as stack:
            stack.enter_context(patch.object(history.db, 'get_all_settings', AsyncMock(return_value={})))
            stack.enter_context(patch.object(history.db, 'add_log', AsyncMock()))
            stack.enter_context(patch.object(history.db, 'add_msg_log', AsyncMock()))
            stack.enter_context(patch.object(history, 'resolve_chat_id', AsyncMock(return_value=-100123)))
            stack.enter_context(patch.object(importer, 'resolve_chat_id', AsyncMock(return_value=-100123)))
            stack.enter_context(patch.object(importer, 'build_link_rewrite_context', AsyncMock(return_value={})))
            stack.enter_context(patch.object(importer, 'get_config', return_value={}))
            stack.enter_context(patch.object(history, 'get_config', return_value={}))
            load = stack.enter_context(patch.object(importer, 'load_json_export', side_effect=AssertionError('重复解析 JSON')))
            group = stack.enter_context(patch.object(importer, 'group_json_messages', return_value=[]))
            await history.process_master_sync('json', 'bot', '', 'target', .5, 0, 0, 'missing.json', json_data=data)
            self.assertEqual(history.sync_state['result']['status'], 'completed')
            load.assert_not_called()
            group.assert_called_once_with(data['messages'], 3)

    async def test_media_scan_yields_event_loop_and_observes_stop(self):
        entered, release = threading.Event(), threading.Event()

        def scan(*_):
            entered.set()
            if not release.wait(2):
                raise AssertionError('扫描阻塞了事件循环')
            return {}

        with ExitStack() as stack:
            stack.enter_context(patch.dict(importer.sync_state, {'stop_requested': False}))
            stack.enter_context(patch.object(importer, 'resolve_chat_id', AsyncMock(return_value=-100123)))
            stack.enter_context(patch.object(importer, 'build_link_rewrite_context', AsyncMock(return_value={})))
            stack.enter_context(patch.object(importer.db, 'get_all_settings', AsyncMock(return_value={})))
            stack.enter_context(patch.object(importer.db, 'add_msg_log', AsyncMock()))
            stack.enter_context(patch.object(importer, 'get_config', return_value={}))
            stack.enter_context(patch.object(importer, '_scan_json_import_media_groups', side_effect=scan))
            stack.enter_context(patch.object(importer, '_log_json_import_scan', AsyncMock()))
            send = stack.enter_context(patch.object(importer, '_select_json_upload_target', AsyncMock()))
            data = {'id': 42, 'type': 'public_channel', 'messages': [{'id': 1, 'type': 'message', 'text': 'stop before send'}]}
            task = asyncio.create_task(importer.process_json_sync('bot', 'target', 'unused.json', .5, False, json_data=data))
            try:
                for _ in range(100):
                    if entered.is_set():
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(entered.is_set())
                importer.sync_state['stop_requested'] = True
                release.set()
                await asyncio.wait_for(task, 2)
                send.assert_not_awaited()
            finally:
                release.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
