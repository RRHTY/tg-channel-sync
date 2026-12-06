from storage import logs as db_logs
import asyncio
import json
import sqlite3
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import database as db
from web import runtime
from web.routes import filters as api_filters
from web.routes import logs as api_logs
from services import sync_services
from services import filter_rules
import test_database as database_tests


class SyncImprovementTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = database_tests.DatabaseTests.asyncSetUp
    asyncTearDown = database_tests.DatabaseTests.asyncTearDown

    async def test_log_cursor_delivers_every_record_in_order(self):
        await db.init_db()
        for table, reader in [('message_logs', db.get_msg_logs_after), ('system_logs', db.get_sys_logs_after)]:
            fields = 'action, detail' if table == 'message_logs' else 'level, message'
            await db._executemany(f'INSERT INTO {table} ({fields}) VALUES (?, ?)', [('INFO', str(i)) for i in range(120)], commit=True)
            ids, cursor = [], 0
            while batch := await reader(cursor):
                ids.extend(row[0] for row in batch)
                cursor = batch[-1][0]
            self.assertEqual(ids, list(range(1, 121)))

    async def test_stream_advances_to_end_of_each_ascending_batch(self):
        await db.init_db()
        with patch.object(runtime, 'SHUTDOWN_EVENT', asyncio.Event()), patch.object(api_logs, 'get_user_auth_status', AsyncMock(return_value={})), patch.object(runtime, 'app_info_cache', {}):
            response = await api_logs.sse_stream(SimpleNamespace(is_disconnected=AsyncMock(return_value=False)))
            stream = response.body_iterator
            try:
                await anext(stream)
                await db._executemany('INSERT INTO message_logs (action, detail) VALUES (?, ?)', [('INFO', str(i)) for i in range(120)], commit=True)
                ids = []
                for _ in range(3):
                    event = json.loads((await anext(stream)).removeprefix('data: '))
                    ids.extend(log['id'] for log in event.get('msg_logs', []))
                self.assertEqual(ids, list(range(1, 121)))
            finally:
                await stream.aclose()

    async def test_rule_migration_preserves_ids_order_and_is_repeatable(self):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute('CREATE TABLE filter_rules (id INTEGER PRIMARY KEY AUTOINCREMENT, rule_type TEXT, pattern TEXT, replacement TEXT, is_case_sensitive INTEGER DEFAULT 0)')
            conn.execute("INSERT INTO filter_rules VALUES (3, 'replace', 'hello', 'hi', 1)")
            conn.execute("INSERT INTO filter_rules VALUES (9, 'drop', 'bye', '', 0)")
        await db.init_db()
        rows = await db.get_all_filter_rules()
        self.assertEqual([(r[0], r[5], r[6]) for r in rows], [(3, 1, 3), (9, 1, 9)])
        await db.move_filter_rule(9, 'up')
        await db.init_db()
        self.assertEqual([r[0] for r in await db.get_all_filter_rules()], [9, 3])

    async def test_edit_enable_reorder_and_delete_refresh_runtime_rules(self):
        await db.init_db()
        await db.add_filter_rule('replace', 'hello', 'bye')
        await db.add_filter_rule('drop', 'bye')
        first, second = await db.get_all_filter_rules()
        self.assertTrue((await db.apply_message_filters('hello', False, ''))[0])
        await db.update_filter_rule(second[0], enabled=False)
        self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'bye'))
        await db.update_filter_rule(second[0], enabled=True)
        await db.move_filter_rule(second[0], 'up')
        self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'bye'))
        await db.update_filter_rule(first[0], replacement='world')
        self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'world'))
        await db.delete_filter_rule(first[0])
        self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'hello'))

    async def test_cached_filters_avoid_repeat_queries_and_reset_on_close(self):
        await db.init_db()
        await db.add_filter_rule('replace', 'hello', 'hi')
        conn = await db._get_connection()
        with patch.object(conn, 'execute', wraps=conn.execute) as execute:
            for _ in range(10):
                self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'hi'))
            reads = [c for c in execute.call_args_list if 'FROM filter_rules' in c.args[0]]
            self.assertEqual(len(reads), 1)
        await db.close_db()
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("UPDATE filter_rules SET replacement = 'new'")
        self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'new'))

    async def test_log_retention_handles_gaps_and_clear(self):
        await db.init_db()
        with patch.object(db_logs, 'get_log_retention_limit', return_value=3):
            for i in range(8):
                await db.add_msg_log('SEND', str(i))
            await db._execute('DELETE FROM message_logs WHERE id = 7', commit=True)
            await db.add_msg_log('SEND', '8')
            self.assertEqual([r[0] for r in await db.get_all_msg_logs()], [6, 8, 9])
            await db.clear_msg_logs()
            await db.add_msg_log('SEND', 'fresh')
            self.assertEqual(len(await db.get_all_msg_logs()), 1)

    async def test_rule_api_updates_preview_and_invalid_edit_preserves_cache(self):
        await db.init_db()
        await db.add_filter_rule('replace', 'hello', 'hi')
        rule = (await api_filters.get_filter_rules())[0]
        self.assertTrue(rule['enabled'])
        result = await api_filters.update_filter_rule(rule['id'], api_filters.FilterRuleUpdate(replacement='bye'))
        self.assertEqual(result['status'], 'success')
        self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'bye'))
        result = await api_filters.update_filter_rule(rule['id'], api_filters.FilterRuleUpdate(pattern='['))
        self.assertEqual(result['status'], 'error')
        self.assertEqual(await db.apply_message_filters('hello', False, ''), (False, 'bye'))
        preview = await api_filters.preview_filter_chain_route(api_filters.FilterChainPreview(text='hello'))
        self.assertEqual(preview['text'], 'bye')
        self.assertEqual(preview['matched_rule_ids'], [rule['id']])


class LinkContextCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_context_is_reused_only_within_one_task(self):
        bot = SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(username='channel')))
        with sync_services.link_rewrite_session():
            for _ in range(5):
                await sync_services.build_link_rewrite_context(bot, -1001, -1002)
            self.assertEqual(bot.get_chat.await_count, 2)
        with sync_services.link_rewrite_session():
            await sync_services.build_link_rewrite_context(bot, -1001, -1002)
        self.assertEqual(bot.get_chat.await_count, 4)

    async def test_realtime_cache_expires_and_separates_clients(self):
        bot = SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(username='first')))
        other = SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(username='other')))
        with patch.object(sync_services.time, 'monotonic', return_value=100):
            await sync_services.build_link_rewrite_context(bot, -1001, -1002)
            await sync_services.build_link_rewrite_context(bot, -1001, -1002)
            context = await sync_services.build_link_rewrite_context(other, -1001, -1002)
            self.assertEqual(context['target_username'], 'other')
            self.assertEqual(bot.get_chat.await_count, 2)
        with patch.object(sync_services.time, 'monotonic', return_value=1000):
            await sync_services.build_link_rewrite_context(bot, -1001, -1002)
        self.assertEqual(bot.get_chat.await_count, 4)


class FilterChainPreviewTests(unittest.TestCase):
    def test_empty_text_does_not_match_replacement_rules(self):
        self.assertFalse(filter_rules.preview_filter_rule('replace', '^', 'prefix', 0, '', 'photo.jpg')['matched'])
        result = filter_rules.preview_filter_chain([(1, 'replace', '^', 'prefix', 0, 1, 1)], '', 'photo.jpg')
        self.assertEqual(result['matched_rule_ids'], [])
        self.assertEqual(result['text'], '')
        result = filter_rules.preview_filter_chain([
            (1, 'replace', 'hello', '', 0, 1, 1),
            (2, 'replace', '^', 'prefix', 0, 1, 2),
        ], 'hello', '')
        self.assertEqual(result['matched_rule_ids'], [1])
        self.assertEqual(result['text'], '')

    def test_chain_uses_order_skips_disabled_and_reports_blocking_rule(self):
        rules = [
            (1, 'replace', 'hello', 'bye', 0, 1, 1),
            (2, 'drop', 'bye', '', 0, 0, 2),
            (3, 'drop', r'\.exe$', '', 0, 1, 3),
            (4, 'replace', 'bye', 'later', 0, 1, 4),
        ]
        result = filter_rules.preview_filter_chain(rules, 'hello', 'file.exe')
        self.assertTrue(result['dropped'])
        self.assertEqual(result['text'], 'bye')
        self.assertEqual(result['matched_rule_ids'], [1, 3])
        self.assertEqual(result['dropped_rule_id'], 3)
