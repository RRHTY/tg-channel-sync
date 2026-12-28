"""Forum routing must not mix receipts, cursors, reply destinations or accounts."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import database as db
from storage import delivery_batch, recovery, state
from services.topics import Topics, message_topic, topic_scope, thread_kwargs


class ForumTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parents[1] / 'temp'))
        await db.close_db()
        self.enterContext(patch.object(state, 'DB_FILE', str(Path(folder) / 'database.db')))
        self.enterContext(patch('storage.connection.ensure_runtime_dirs'))
        self.enterContext(patch('storage.schema.pyrogram_user_session_base', return_value=Path(folder) / 'no-login'))
        await db.init_db()
        self.addAsyncCleanup(db.close_db)
        self.addCleanup(delivery_batch.reset_page)

    async def test_targets_share_only_the_same_destination(self):
        with topic_scope(Topics(10, 31)):
            await db.save_msg_mapping(-111, 101, -222, 400, sender_identity='bot:4')
            await db.prepare_message_delivery(-111, -222, [102])
            await delivery_batch.preload(-111, -222, [101, 102])
            self.assertEqual(delivery_batch.lookup(-111, -222, 0, 101)[0], 'mapped')
        with topic_scope(Topics(0, 31)):
            self.assertTrue(await db.is_message_synced(-111, 101, -222))
            self.assertEqual(await db.get_message_sender_identity(-111, 101, -222), 'bot:4')
            self.assertTrue(await db.get_message_delivery(-111, 102, -222))
        with topic_scope(Topics(10, 32)):
            self.assertIsNone(delivery_batch.lookup(-111, -222, 0, 101))
            self.assertIsNone(await db.get_message_delivery(-111, 102, -222))
            self.assertIsNone(await db.get_target_msg_id(-111, 101, -222))
            await db.save_msg_mapping(-111, 101, -222, 401)
            await db.save_msg_mapping(-111, 102, -222, 402)
        self.assertIsNone(await db.get_target_msg_id(-111, 101, -222))
        rows = await recovery.review_items()
        self.assertEqual([(r['source_topic_id'], r['target_topic_id']) for r in rows], [(10, 31)])

    async def test_rules_and_cycle_detection(self):
        for source, target in [(10, 31), (11, 32)]:
            await db.add_channel_mapping(-111, -222, source_topic_id=source, target_topic_id=target)
        rules = await db.get_target_channel_mappings(-111)
        self.assertEqual({r['target_topic_id'] for r in rules}, {31, 32})
        self.assertTrue(await db.would_create_channel_mapping_cycle(-222, -111, source_topic_id=31, target_topic_id=10))
        self.assertFalse(await db.would_create_channel_mapping_cycle(-222, -111, source_topic_id=32, target_topic_id=10))
        self.assertTrue(await db.would_create_channel_mapping_cycle(-222, -111, source_topic_id=0, target_topic_id=10))
        self.assertFalse(await db.would_create_channel_mapping_cycle(-222, -222, source_topic_id=32, target_topic_id=31))

    async def test_topic_context_never_leaks_between_tasks(self):
        async def task(target):
            with topic_scope(Topics(0, target)):
                await asyncio.sleep(0)
                return thread_kwargs()
        self.assertEqual(await asyncio.gather(task(1), task(8)), [{}, {'message_thread_id': 8}])
        self.assertEqual(thread_kwargs(), {})

    def test_general_and_ordinary_reply_threads(self):
        msg = SimpleNamespace(chat=SimpleNamespace(is_forum=False), message_thread_id=23)
        self.assertEqual(message_topic(msg), 0)
        msg.chat.is_forum = True
        self.assertEqual(message_topic(msg), 1)
        msg.is_topic_message = True
        self.assertEqual(message_topic(msg), 23)

    async def test_recovery_includes_both_topics_and_rechecks_scope(self):
        from web.routes.recovery import Resolution

        x = (-111, -222, 0, 10, 31)
        y = (-111, -222, 0, 20, 31)
        await recovery.save_failures(x, [], "API", unread={13})
        await recovery.save_failures(y, [], "API", unread={13})
        await recovery.save_failures(x, [], "API", checked={13})
        self.assertEqual(await recovery.retry_ids(y, [13]), {13})
        with self.assertRaises(ValueError):
            await recovery.retry_ids(x, [13])
        with topic_scope(Topics(10, 31)):
            await db.prepare_message_delivery(-111, -222, [13])
        rows = await recovery.review_items()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_topic_id"], 10)
        payload = Resolution(source=-111, target=-222, owner=0, items=rows,
                             source_topic_id=10, target_topic_id=31, target_msg_id=800)
        with self.assertRaises(ValueError):
            await recovery.resolve_items(y, payload.items, 800)
        await recovery.resolve_items(payload.scope, payload.items, 800)
        self.assertEqual(await recovery.review_items(), [])
        with topic_scope(Topics(0, 31)):
            self.assertEqual(await db.get_target_msg_id(-111, 13, -222), 800)
        self.assertIsNone(await db.get_target_msg_id(-111, 13, -222))

    async def test_editing_one_rule_never_advances_a_sibling_cursor(self):
        from web.routes import mappings as routes
        from web import runtime

        first, second = [await db.add_channel_mapping(
            -100123, -100456, source_mode="public_user", source_ref="source", last_polled_message_id=20,
            source_topic_id=10, target_topic_id=topic) for topic in (31, 32)]
        engine = SimpleNamespace(get_public_channel_last_message_id=AsyncMock(return_value=25))
        with patch.object(runtime, "_get_loaded_or_patched_bot_engine", return_value=engine), \
             patch.object(routes, "validate_topics", AsyncMock(return_value={"target_topic_title": "next"})):
            for change, status in [(32, "error"), (33, "success")]:
                result = await routes.update_mapping(-100123, -100456, routes.MappingUpdate(target_topic_id=change), first)
                self.assertEqual(result["status"], status)
        # 已被替换的旧轮询页不能覆盖修改后的游标。
        await db.update_public_user_poll_position(-100123, "source", 800, -100456,
                                                  rule_id=first, source_topic_id=10, target_topic_id=31)
        rules = (await routes.get_mappings())["mappings"]
        self.assertEqual({r["target_topic_id"]: r["last_polled_message_id"] for r in rules}, {32: 20, 33: 25})
        await routes.delete_mapping(-100123, -100456, first)
        self.assertEqual([r["rule_id"] for r in (await routes.get_mappings())["mappings"]], [second])

    async def test_bot_ignores_other_topics_and_preserves_thread_on_copy(self):
        from sync_worker.realtime import bot_events

        await db.add_channel_mapping(-100123, -100456, source_topic_id=10, target_topic_id=31)
        bot = SimpleNamespace(id=999, copy_message=AsyncMock(return_value=SimpleNamespace(message_id=600)))
        message = SimpleNamespace(chat=SimpleNamespace(id=-100123, title="a", is_forum=True), message_id=42,
                                  is_topic_message=True, message_thread_id=11, text="hello", html_text="hello",
                                  caption=None, media_group_id=None, quote=None)
        async def run(action, **_):
            return await action()
        with patch.object(bot_events.state, "aiogram_bot", bot), \
             patch.object(bot_events, "execute_with_network_retry", run), \
             patch.object(bot_events, "get_msg_type", return_value="text"), \
             patch.object(bot_events, "get_chat_name", return_value="a"), \
             patch.object(bot_events, "build_link_rewrite_context", AsyncMock(return_value=None)), \
             patch.object(bot_events, "_debug_terminal_logs_enabled", return_value=False):
            await bot_events.handle_new_post(message)
            bot.copy_message.assert_not_called()
            message.message_thread_id = 10
            await bot_events.handle_new_post(message)
            await bot_events.handle_new_post(message)
        bot.copy_message.assert_awaited_once()
        self.assertEqual(bot.copy_message.await_args.kwargs["message_thread_id"], 31)

    async def test_old_main_topic_mappings_and_links(self):
        from services.sync_services import rewrite_message_links

        await db.save_msg_mapping(-100123, 77, -100456, 99)
        with topic_scope(Topics(8, 1)):
            self.assertEqual(await db.get_target_msg_id(-100123, 77, -100456), 99)
        with topic_scope(Topics(8, 31)):
            await db.save_msg_mapping(-100123, 77, -100456, 100)
            text, count = await rewrite_message_links(
                "https://t.me/c/123/8/77 https://t.me/c/123/77?thread=8", -100123, {"target_id": -100456})
            self.assertEqual((text, count), ("https://t.me/c/456/31/100 https://t.me/c/456/31/100", 2))

    async def test_topic_messages_keep_private_source_owner(self):
        with topic_scope(Topics(0, 31)):
            with db.dialog_scope(123):
                await db.save_msg_mapping(444, 5, -100456, 9)
                await delivery_batch.preload(444, -100456, [5, 6])
                self.assertEqual(delivery_batch.lookup(444, -100456, 123, 5)[0], 'mapped')
            with db.dialog_scope(456):
                self.assertIsNone(await db.get_target_msg_id(444, 5, -100456))
        self.assertEqual(await db.get_all_target_msg_mappings(444, 5), [])

    async def test_saved_poll_positions_are_scoped_by_topic_and_account(self):
        await db.bind_saved_message_account(123)
        self.addCleanup(db.clear_saved_message_account)
        for t in (10, 11):
            await db.add_channel_mapping(-100123, -1, target_type='saved', source_mode='public_user', source_ref='test',
                                         last_polled_message_id=30 + t, source_topic_id=t)
        groups = await db.get_public_user_mapping_groups()
        first = next(x for group in groups for x in group["mappings"] if x["source_topic_id"] == 10)
        await db.update_public_user_poll_position(-100123, "test", 55, -1, rule_id=first["rule_id"], source_topic_id=10)
        groups = await db.get_public_user_mapping_groups()
        self.assertEqual({r["source_topic_id"]:r["last_polled_message_id"] for g in groups for r in g["mappings"]}, {10:55,11:41})
        await db.bind_saved_message_account(456)
        other = (await db.get_public_user_mapping_groups())[0]
        self.assertEqual([x["last_polled_message_id"] for x in other["mappings"]], [0,0])

    async def test_topic_pages_keep_forward_order_and_skip_root_and_other_topics(self):
        from sync_worker.clone import topic_history
        from sync_worker.runtime import sync_state

        def item(mid, topic=8, service=False):
            return SimpleNamespace(id=mid, empty=False, chat=SimpleNamespace(id=-100123),
                                   service=service, is_topic_message=True, message_thread_id=topic)
        app = SimpleNamespace(resolve_peer=AsyncMock(return_value=object()), invoke=AsyncMock(side_effect=[
            SimpleNamespace(messages=[item(23), item(17), item(8, service=True)]),
            SimpleNamespace(messages=[item(60), item(39, 9), item(38)]),
        ]))
        async def fetch(action, **kwargs):
            return await action()
        with patch.dict(sync_state, stop_requested=False, total=0), \
             patch.object(topic_history, "execute_with_network_retry", fetch), \
             patch.object(topic_history.utils, "parse_messages", AsyncMock(
                 side_effect=lambda app, page, replies: page.messages)):
            pages = [[m.id for m in page] async for page in topic_history.topic_pages(app, -100123, 8, 1, 40)]
        self.assertEqual(pages, [[17, 23], [38]])
        self.assertEqual([c.args[0].offset_id for c in app.invoke.await_args_list], [9, 24])

    async def test_invalid_topic_and_closed_destination_cannot_fall_back(self):
        from services.forum_catalog import validate_topics
        user = SimpleNamespace(is_initialized=True, resolve_peer=AsyncMock(return_value=object()),
                               invoke=AsyncMock(return_value=SimpleNamespace(topics=[
                                   SimpleNamespace(id=8, title="closed", closed=True),
                                   SimpleNamespace(id=20, title="open", closed=False)])))
        engine = SimpleNamespace(pyro_user_app=user)
        titles = await validate_topics(engine, Topics(8, 20), -100123, -100123)
        self.assertEqual(titles["source_topic_title"], "closed")
        self.assertEqual(user.invoke.await_count, 1)
        for tid in [8, 99]:
            with self.assertRaises(ValueError):
                await validate_topics(engine, Topics(20, tid), -100123, -100123)
        with self.assertRaises(ValueError):
            Topics(0, 8).validate("channel", "channel", True)

    async def test_upgrade_preserves_receipt_failure_rule_and_prior_delivery(self):
        from storage import schema
        import aiosqlite

        async with aiosqlite.connect(":memory:") as conn:
            await conn.executescript("""
                CREATE TABLE channel_mappings (id INTEGER PRIMARY KEY, source_id INTEGER, target_id INTEGER,
                    enabled INTEGER, last_polled_message_id INTEGER, UNIQUE(source_id,target_id));
                INSERT INTO channel_mappings VALUES (9,-100123,-100456,0,88);
                CREATE TABLE message_sync_receipts (source_channel_id INTEGER,source_msg_id INTEGER,
                    target_channel_id INTEGER,owner_user_id INTEGER,status TEXT,reason TEXT,updated_at TEXT);
                INSERT INTO message_sync_receipts VALUES (-100123,7,-100456,0,'unconfirmed','missing','2025-04-04');
                CREATE TABLE history_failures (source_channel_id INTEGER,source_msg_id INTEGER,
                    target_channel_id INTEGER,owner_user_id INTEGER,mode TEXT);
                INSERT INTO history_failures VALUES (-100123,8,-100456,0,'API');
            """)
            for _ in range(2):
                await schema._migrate_channel_mappings(conn)
                await schema._migrate_message_mappings(conn)
                await schema._ensure_supporting_tables(conn)
            self.assertEqual(await (await conn.execute(
                "SELECT id,enabled,last_polled_message_id,source_topic_id,target_topic_id FROM channel_mappings"
            )).fetchall(), [(9, 0, 88, 0, 0)])
            self.assertEqual(await (await conn.execute(
                "SELECT source_msg_id,status,updated_at,target_topic_id FROM message_sync_receipts"
            )).fetchall(), [(7, "unconfirmed", "2025-04-04", 0)])
            self.assertEqual(await (await conn.execute(
                "SELECT source_msg_id,mode,params,source_topic_id FROM history_failures"
            )).fetchall(), [(8, "API", "", 0)])

    async def test_bot_and_history_reservation_survive_a_stale_precheck(self):
        from sync_worker.runtime.state import DeliveryGuard, SyncDeliveryPendingError
        from sync_worker.realtime import bot_events
        started, release = asyncio.Event(), asyncio.Event()

        async def copy(**kwargs):
            started.set()
            await release.wait()
            return SimpleNamespace(message_id=120)

        await db.add_channel_mapping(-100123, -100456, source_topic_id=10, target_topic_id=31)
        msg = SimpleNamespace(chat=SimpleNamespace(id=-100123, title="a"), message_id=12, is_topic_message=True,
                              message_thread_id=10, text="hi", html_text="hi", caption=None, media_group_id=None, quote=None)
        bot = SimpleNamespace(id=1234, copy_message=AsyncMock(side_effect=copy))
        async def run(action, **_):
            return await action()

        with patch.object(bot_events.state, "aiogram_bot", bot), \
             patch.object(bot_events, "execute_with_network_retry", run), \
             patch.object(bot_events, "get_msg_type", return_value="text"), \
             patch.object(bot_events, "get_chat_name", return_value="a"), \
             patch.object(bot_events, "build_link_rewrite_context", AsyncMock(return_value=None)), \
             patch.object(bot_events, "_debug_terminal_logs_enabled", return_value=False):
            work = asyncio.create_task(bot_events.handle_new_post(msg))
            try:
                await asyncio.wait_for(started.wait(), 3)
                with topic_scope(Topics(0, 31)):
                    self.assertIsNotNone(await db.get_message_delivery(-100123, 12, -100456))
            finally:
                release.set()
                await work
        with topic_scope(Topics(0, 31)):
            # 历史任务已预取旧状态，此时机器人完成并移除了占位。
            late = AsyncMock()
            with self.assertRaises(SyncDeliveryPendingError):
                await DeliveryGuard(-100123, -100456, [12]).send(late)
            late.assert_not_called()
            self.assertEqual(await db.get_target_msg_id(-100123, 12, -100456), 120)

    async def test_blocked_poll_never_starves_another_topics_next_page(self):
        from sync_worker.realtime import public_poller as poller
        from sync_worker.runtime import sync_state

        for target in (31,32):
            await db.add_channel_mapping(-100123, -100456, source_mode="public_user", source_ref="feed",
                                         source_topic_id=10, target_topic_id=target)
        async def page(app, ref, cursor):
            return [SimpleNamespace(id=i, chat=SimpleNamespace(id=-100123), media_group_id=None,
                                    is_topic_message=True, message_thread_id=10) for i in range(cursor + 1, 22)]
        async def send(bot, app, src, mapping, *args):
            return "failed" if mapping["target_topic_id"] == 31 else "sent_mapped"

        with patch.dict(sync_state, is_syncing=False), patch.object(poller, "get_config", return_value={}), \
             patch.object(poller, "load_public_channel_new_messages", page), \
             patch.object(poller, "_process_public_target", send):
            for _ in range(2):
                for group in await db.get_public_user_mapping_groups():
                    try:
                        await poller.process_public_channel_mapping_group(None, None, group)
                    except RuntimeError as exc:
                        self.assertIn("轮询消息处理未完成", str(exc))
            rows = await db.get_all_channel_mappings()
            self.assertEqual({row[15]:row[7] for row in rows}, {31:0,32:21})

    async def test_poll_rejects_username_reassigned_to_another_forum(self):
        from sync_worker.realtime import public_poller as poller
        from sync_worker.runtime import sync_state
        await db.add_channel_mapping(-100123, -100456, source_mode="public_user", source_ref="feed", target_topic_id=31)
        group = (await db.get_public_user_mapping_groups())[0]
        msg = SimpleNamespace(id=5, chat=SimpleNamespace(id=-100999), media_group_id=None)
        with patch.dict(sync_state, is_syncing=False), \
             patch.object(poller, "load_public_channel_new_messages", AsyncMock(return_value=[msg])), \
             patch.object(poller, "_process_public_target", AsyncMock(return_value="sent_mapped")) as send:
            with self.assertRaisesRegex(ValueError, "来源"):
                await poller.process_public_channel_mapping_group(None, None, group)
            send.assert_not_called()
            self.assertEqual((await db.get_all_channel_mappings())[0][7], 0)

    async def test_failed_page_registers_held_album_and_resume_boundary(self):
        from sync_worker.clone import process as history

        async def interrupted(*args):
            yield [SimpleNamespace(id=i, media_group_id=101) for i in (50,51)]
            raise history.SyncNetworkRetryExhaustedError("offline")

        with topic_scope(Topics(10,31)), patch.object(history, "topic_pages", interrupted), \
             patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot, ref: int(ref))), \
             patch.object(history, "get_config", return_value={}), patch.dict(history.sync_state, stop_requested=False):
            await history.process_master_sync("api", "user", "-100123", "-100456", 1, 1, 200, "")
            result = history.sync_state["result"]
        self.assertIn("ID 50", result["error"])
        self.assertEqual(result["failed_batches"], 1)
        self.assertEqual([r["id"] for r in await recovery.review_items()], [50,51])

    async def test_live_topic_timeout_is_not_retried_and_local_failure_creates_no_receipt(self):
        from sync_worker.realtime import bot_events
        msg = SimpleNamespace(chat=SimpleNamespace(id=-100123, title='a'), message_id=72, text='a', html_text='a',
                              caption=None, media_group_id=None, quote=None, is_topic_message=True, message_thread_id=7)
        await db.add_channel_mapping(-100123, -100456, source_topic_id=7, target_topic_id=31)
        await db.add_channel_mapping(-100123, -100456, source_topic_id=7, target_topic_id=32, realtime_sender='user')
        bot = SimpleNamespace(id=1234, copy_message=AsyncMock(side_effect=ConnectionError('connection reset by peer')))
        with patch.object(bot_events.state, "aiogram_bot", bot), \
             patch.object(bot_events.state, "pyro_user_app", None), \
             patch.object(bot_events, "get_msg_type", return_value="text"), \
             patch.object(bot_events, "get_chat_name", return_value="a"), \
             patch.object(bot_events, "build_link_rewrite_context", AsyncMock(return_value=None)), \
             patch.object(bot_events, "_debug_terminal_logs_enabled", return_value=False):
            await bot_events.handle_new_post(msg)
            await bot_events.handle_new_post(msg)
        bot.copy_message.assert_awaited_once()
        self.assertEqual([(r["target_topic_id"], r["status"]) for r in await recovery.review_items()],
                         [(31, "unconfirmed")])

    async def test_partial_realtime_album_preserves_pending_member_and_sends_rest(self):
        from sync_worker.realtime import bot_events
        bot = SimpleNamespace(id=111, copy_messages=AsyncMock(return_value=[SimpleNamespace(message_id=910)]))
        album = [SimpleNamespace(message_id=mid, text=None, caption='a', html_text='a', document=None, video=None)
                 for mid in (7,8)]
        rule = dict(rule_id=11, source_topic_id=10, target_topic_id=31, target_id=-100456, realtime_sender='bot')
        with topic_scope(Topics(10, 31)):
            await db.prepare_message_delivery(-100123, -100456, [7])
        with patch.object(bot_events.state, 'media_group_cache', {'a':album}), \
             patch.object(bot_events.state, 'aiogram_bot', bot), \
             patch.object(bot_events, 'get_msg_type', return_value='photo'), \
             patch.object(bot_events, 'build_link_rewrite_context', AsyncMock(return_value=None)):
            await bot_events._process_realtime_media_group('a', -100123, [rule], 'demo')
        self.assertEqual(bot.copy_messages.await_args.kwargs['message_ids'], [8])
        with topic_scope(Topics(10,31)):
            self.assertEqual(await db.get_target_msg_id(-100123, 8, -100456), 910)
            self.assertIsNotNone(await db.get_message_delivery(-100123, 7, -100456))

    async def test_unknown_upload_cannot_fall_back_to_another_account(self):
        from sync_worker.runtime.topic_delivery import TopicSubmission, may_switch_sender, use_submission
        submit = TopicSubmission(-100123,-100456,[9])
        with topic_scope(Topics(7, 31)), use_submission(submit):
            exc = ConnectionError("connection reset by peer")
            with self.assertRaises(ConnectionError):
                await submit.send(AsyncMock(side_effect=exc))
            self.assertFalse(may_switch_sender(exc))
            await submit.unconfirmed('test')
            self.assertEqual((await db.get_message_delivery(-100123, 9, -100456))['state'], 'unconfirmed')

    async def test_rich_peer_lookup_failure_never_reserves_the_message(self):
        from sync_worker.rich_messages import realtime
        user = SimpleNamespace(is_initialized=True, rnd_id=lambda:1,
                               resolve_peer=AsyncMock(side_effect=ValueError('no peer')), invoke=AsyncMock())
        msg = SimpleNamespace(chat=SimpleNamespace(id=-100123), message_id=80)
        content = {"blocks":[]}
        mapping = {"source_topic_id":7, "target_id":-100456, "target_topic_id":31, "realtime_sender":"user"}
        with patch.object(realtime, "prepare_rich_message", AsyncMock(return_value=content)), \
             patch.object(realtime, "get_rich_message", return_value=content), \
             patch.object(realtime, "build_link_rewrite_context", AsyncMock(return_value=None)), \
             patch.object(realtime, "rewrite_rich_links", AsyncMock(return_value=(content, 0))), \
             patch.object(realtime, "resolve_reply_for_forward", AsyncMock(return_value=None)):
            await realtime.sync_rich_post(msg, [mapping], object(), user)
        user.resolve_peer.assert_awaited_once()
        user.invoke.assert_not_awaited()
        self.assertEqual(await recovery.review_items(), [])

    async def test_rich_copy_reserves_at_forward_rpc_and_keeps_target_topic(self):
        from pyrogram import raw
        from sync_worker.rich_messages.user_copy import copy_rich_message_via_user
        from sync_worker.runtime.state import DeliveryGuard

        async def resolve(peer):
            self.assertIsNone(await db.get_message_delivery(-100123, 80, -100456))
            return raw.types.InputPeerChannel(channel_id=abs(peer), access_hash=0)

        async def invoke(request):
            self.assertEqual((await db.get_message_delivery(-100123, 80, -100456))['state'], 'sending')
            self.assertEqual(request.top_msg_id, 31)
            self.assertIsNone(request.reply_to)
            return SimpleNamespace(updates=[raw.types.UpdateMessageID(id=91, random_id=5)])

        user = SimpleNamespace(resolve_peer=resolve, invoke=invoke, rnd_id=lambda:5)
        with topic_scope(Topics(7,31)):
            transport = DeliveryGuard(-100123, -100456, [80]).wrap_client(user)
            sent = await copy_rich_message_via_user(transport, -100123, 80, -100456)
            self.assertEqual(sent.message_id, 91)
