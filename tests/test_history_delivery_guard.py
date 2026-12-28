from storage import connection as db_connection
from storage import schema as db_schema
from storage import state as db_state
import sqlite3
import asyncio
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import database
from pyrogram import raw
from pyrogram.errors import BadRequest, FloodWait
from telegram_runtime import user_auth
from sync_worker.clone import process as history
from sync_worker.runtime import flood_wait
from sync_worker.runtime.result import SyncResult


class HistoryDeliveryGuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")
        self.original_db = db_state.DB_FILE
        self.original_dirs = db_connection.ensure_runtime_dirs
        self.session_patch = patch.object(db_schema, "pyrogram_user_session_base", return_value=Path(self.temp.name) / "fake-session", create=True)
        self.session_patch.start()
        database.clear_saved_message_account()
        await database.close_db()
        db_state.DB_FILE = str(Path(self.temp.name) / "data.db")
        db_connection.ensure_runtime_dirs = lambda: None
        await database.init_db()
        self.stack = ExitStack()
        self.stack.enter_context(patch.dict(history.sync_state, {"current": 0, "skipped": 0,
            "stop_requested": False, "mode": "API"}))
        self.stack.enter_context(patch.object(history, "build_link_rewrite_context", AsyncMock(return_value={})))
        self.stack.enter_context(patch.object(history, "rewrite_message_links", AsyncMock(side_effect=lambda text, *_: (text, 0))))
        self.stack.enter_context(patch.object(history, "resolve_reply_target", AsyncMock(return_value=None)))
        self.stack.enter_context(patch.object(history, "rewrite_media_group_captions", AsyncMock(
            side_effect=lambda source, target, group, **_: (["" for _ in group], False, 0))))
        self.stack.enter_context(patch.object(history.asyncio, "sleep", AsyncMock()))
        async def perform(action, **kwargs):
            return await action()
        self.stack.enter_context(patch.object(history, "execute_with_network_retry", perform))
        self.stack.enter_context(patch.object(history, "_execute_with_clone_retry_interruptibly", perform))
        async def selected(client, group, **kwargs):
            return await client.send_media_group(chat_id=kwargs["chat_id"], media=group)
        self.stack.enter_context(patch.object(history, "_copy_selected_api_media_group", selected))

    async def asyncTearDown(self):
        self.stack.close()
        await database.close_db()
        db_state.DB_FILE = self.original_db
        db_connection.ensure_runtime_dirs = self.original_dirs
        database.clear_saved_message_account()
        self.session_patch.stop()
        self.temp.cleanup()

    def messages(self):
        return [SimpleNamespace(id=i, text=None, caption=None, photo=SimpleNamespace(file_id=f"photo-{i}"))
                for i in (1, 2)]

    async def test_album_flood_wait_retries_same_group_without_advancing(self):
        history.sync_state["is_syncing"] = True
        delivered = [SimpleNamespace(id=i) for i in (901, 902)]
        app = SimpleNamespace(send_media_group=AsyncMock(side_effect=[FloodWait(1715), FloodWait(2), delivered]))
        outcome = SyncResult()
        countdown = []

        async def observe(seconds):
            if seconds:
                countdown.append(history.sync_state["current_text"])
                for mid in (1, 2):
                    self.assertIsNone(await database.get_message_delivery(10, mid, 20))

        with patch.object(flood_wait, "monotonic", side_effect=[0, 0, 1714, 1715, 1715, 1715, 1717]), \
             patch.object(history.asyncio, "sleep", observe):
            await history.sync_media_group("api", "user", app, app, 10, 20, self.messages(), 0, False, outcome=outcome)
        self.assertEqual(countdown, [f"Telegram 发送限速，{n} 秒后重试消息 1" for n in (1715, 1, 2)])
        self.assertEqual((outcome.sent, outcome.failed, history.sync_state["current"]), (2, 0, 2))
        self.assertEqual(app.send_media_group.await_count, 3)
        self.assertEqual([await database.get_target_msg_id(10, i, 20) for i in (1, 2)], [901, 902])

    async def test_api_sends_expose_short_waits_without_changing_reads(self):
        client = user_auth.Client.__new__(user_auth.Client)
        history.sync_state["is_syncing"] = True
        with patch.object(user_auth.PyrogramClient, "invoke", AsyncMock()) as invoke:
            for request, threshold in [(raw.functions.messages.SendMultiMedia, 0),
                                       (raw.functions.messages.SendMedia, 0),
                                       (raw.functions.messages.GetHistory, 60)]:
                await client.invoke(request.__new__(request), sleep_threshold=60)
                self.assertEqual(invoke.await_args.args[-1], threshold)

    async def test_stop_during_flood_wait_releases_single_and_allows_normal_resume(self):
        app = SimpleNamespace(copy_message=AsyncMock(side_effect=[FloodWait(120), SimpleNamespace(id=901)]))
        async def stop(_):
            history.sync_state["stop_requested"] = True

        args = ("api", "user", app, app, 10, 20, self.messages()[0], 0, False)
        with patch.object(history.asyncio, "sleep", stop), self.assertRaises(asyncio.CancelledError):
            await history.sync_single_message(*args)
        self.assertIsNone(await database.get_message_delivery(10, 1, 20))
        self.assertEqual(app.copy_message.await_count, 1)
        history.sync_state["stop_requested"] = False
        self.assertEqual(await history.sync_single_message(*args), "sent_mapped")

    async def test_stop_during_interval_preserves_rejected_album_count(self):
        app = SimpleNamespace(send_media_group=AsyncMock(side_effect=BadRequest("MEDIA_INVALID")))
        outcome = SyncResult()
        async def stop(_):
            history.sync_state["stop_requested"] = True

        with patch.object(history.asyncio, "sleep", stop):
            await history.sync_media_group("api", "user", app, app, 10, 20, self.messages(), 5, False, outcome=outcome)
        self.assertEqual(outcome.failed, 2)
        self.assertEqual(app.send_media_group.await_count, 1)
        for mid in (1, 2):
            self.assertIsNone(await database.get_message_delivery(10, mid, 20))

    async def test_progress_visible_during_interval_before_next_send(self):
        from sync_worker.runtime.control import run

        for album in (None, 7):
            with self.subTest(album=album):
                items = self.messages()
                for item in items:
                    item.empty, item.media_group_id = False, album
                app = SimpleNamespace(copy_message=AsyncMock(return_value=SimpleNamespace(id=901)),
                                      send_media_group=AsyncMock(return_value=[SimpleNamespace(id=902), SimpleNamespace(id=903)]))
                intervals = []

                async def stop_in_interval(seconds):
                    intervals.append((seconds, run.snapshot()["sent"]))
                    history.sync_state["stop_requested"] = True

                target = "-1002" if album else "-1003"
                with patch.object(history.bot_engine, "pyro_user_app", app), \
                     patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot, ref: int(ref))), \
                     patch.object(history, "_safe_get_messages", AsyncMock(return_value=items)), \
                     patch.object(run, "interval", stop_in_interval):
                    await history.process_master_sync("api", "user", "-1001", target, 5, 1, 2, "")
                self.assertEqual(intervals, [(5, 2 if album else 1)])
                self.assertEqual(app.copy_message.await_count + app.send_media_group.await_count, 1)
                self.assertEqual(history.sync_state["result"]["status"], "stopped")

    async def test_retry_fetches_only_confirmed_failures_and_skips_prior_success(self):
        from storage import recovery
        from web.routes.recovery import RetrySelection

        app = SimpleNamespace(copy_message=AsyncMock(side_effect=[BadRequest("MEDIA_INVALID"), SimpleNamespace(id=902), SimpleNamespace(id=903)]))
        async def fetch(app, source_id, msg_ids):
            return [SimpleNamespace(id=i, text=None, caption=None, photo=SimpleNamespace(file_id="f"),
                                    empty=False, media_group_id=None) for i in msg_ids]
        with patch.object(history.bot_engine, "pyro_user_app", app), \
             patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot,ref: int(ref))), \
             patch.object(history, "_safe_get_messages", AsyncMock(side_effect=fetch)) as reads:
            args = ("api","user","-1001","-1002",.5,1,2,"")
            history.sync_state["params"] = {"mode": "api", "delay": .5, "force_send": "1"}
            await history.process_master_sync(*args)
            self.assertEqual(history.sync_state["result"]["failed"], 1)
            rows = await recovery.review_items()
            self.assertEqual([r["id"] for r in rows], [1])
            self.assertTrue(rows[0]["reason"])
            self.assertEqual(rows[0]["params"], {"mode": "api", "delay": .5, "force_send": "0"})
            self.assertEqual(history.sync_state["last_scope"], "-1001/-1002/0")
            selection = RetrySelection(source=-1001,target=-1002,owner=0,ids=[1])
            await history.process_master_sync(*args, retry=selection)
            self.assertEqual(reads.await_args.kwargs["msg_ids"], [1])
            self.assertEqual(await database.get_target_msg_id(-1001, 2, -1002), 902)
            self.assertEqual(await database.get_target_msg_id(-1001, 1, -1002), 903)
            self.assertEqual(await recovery.review_items(), [])
            self.assertEqual(app.copy_message.await_count, 3)

    async def test_failed_page_retries_exact_ids_without_resending_or_leaving_empty_ids(self):
        from storage import recovery
        from web.routes.recovery import RetrySelection

        await database.save_msg_mapping(-1001, 2, -1002, 902)
        await database.prepare_message_delivery(-1001, -1002, [3])
        await database.mark_message_delivery_unconfirmed(-1001, -1002, [3], "unknown")
        items = self.messages()
        for item in items:
            item.empty, item.media_group_id = False, None
        app = SimpleNamespace(get_messages=AsyncMock(side_effect=[RuntimeError("read failed"), [items[0]]]),
                              copy_message=AsyncMock(return_value=SimpleNamespace(id=901)))
        args = ("api", "user", "-1001", "-1002", .5, 1, 4, "")
        with patch.object(history.bot_engine, "pyro_user_app", app), \
             patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot, ref: int(ref))), \
             patch.object(history.run, "interval", AsyncMock()):
            history.sync_state["params"] = {"mode": "api", "force_send": "1"}
            await history.process_master_sync(*args)
            result = history.sync_state["result"]
            self.assertEqual((result["failed_batches"], result["failed"]), (1, 0))
            rows = [row for row in await recovery.review_items() if row["status"] == "failed"]
            self.assertEqual([row["id"] for row in rows], [1, 4])
            self.assertIn("读取", rows[0]["reason"])
            self.assertEqual(rows[0]["params"]["force_send"], "0")
            app.copy_message.assert_not_awaited()
            # 重新打开数据库后，补读仍只处理原会话的异常编号。
            await database.close_db()
            await database.init_db()
            retry = RetrySelection(source=-1001, target=-1002, owner=0, ids=[1, 4])
            await history.process_master_sync(*args, retry=retry)
            self.assertEqual(app.get_messages.await_args.args, (-1001, [1, 4]))
            self.assertEqual(app.copy_message.await_count, 1)
            self.assertEqual(await database.get_target_msg_id(-1001, 2, -1002), 902)
            self.assertEqual([(r["id"], r["status"]) for r in await recovery.review_items()], [(3, "unconfirmed")])

    async def test_topics_fallback_distinguishes_read_error_from_missing_message(self):
        from storage import recovery
        items = self.messages()
        for item in items:
            item.empty, item.media_group_id = False, None
        items[1].id = 4
        app = SimpleNamespace(get_messages=AsyncMock(side_effect=[
            TypeError("missing topics"), items[0], ValueError("broken item"), None, items[1], []]),
            copy_message=AsyncMock(side_effect=[SimpleNamespace(id=901), SimpleNamespace(id=904)]))
        with patch.object(history.bot_engine, "pyro_user_app", app), \
             patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot, ref: int(ref))), \
             patch.object(history.run, "interval", AsyncMock()):
            await history.process_master_sync("api", "user", "-1001", "-1002", .5, 1, 4, "")
            result = history.sync_state["result"]
            self.assertEqual((result["status"], result["sent"], result["failed_batches"]), ("partial_failed", 2, 1))
            self.assertEqual([r["id"] for r in await recovery.review_items()], [2])
            # 普通续传读到空号后也要消除对应的读取异常。
            await history.process_master_sync("api", "user", "-1001", "-1002", .5, 2, 2, "")
            self.assertEqual(await recovery.review_count(), 0)
            self.assertEqual(app.copy_message.await_count, 2)

    async def test_read_gap_defers_touching_album_only_and_keeps_next_album(self):
        from storage import recovery

        def photo(mid, album):
            return SimpleNamespace(id=mid, empty=False, media_group_id=album,
                                   photo=SimpleNamespace(file_id=str(mid)), text=None, caption=None)

        app = SimpleNamespace(get_messages=AsyncMock(side_effect=[
            [photo(100, 7)], TypeError("missing topics"), ValueError("broken item"),
            photo(102, 7), photo(103, 8), photo(104, 8)]),
            send_media_group=AsyncMock(return_value=[SimpleNamespace(id=903), SimpleNamespace(id=904)]))
        with patch.object(history.bot_engine, "pyro_user_app", app), \
             patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot, ref: int(ref))), \
             patch.object(history.run, "interval", AsyncMock()):
            await history.process_master_sync("api", "user", "-1001", "-1002", .5, 1, 104, "")
        self.assertEqual([r["id"] for r in await recovery.review_items()], [100, 101, 102])
        self.assertEqual(await database.get_target_msg_id(-1001, 103, -1002), 903)
        self.assertEqual(await database.get_target_msg_id(-1001, 104, -1002), 904)

    async def test_album_read_gap_survives_type_filter_and_next_page_cancellation(self):
        from storage import recovery

        items = [SimpleNamespace(id=98, empty=False, media_group_id=7, photo=True),
                 SimpleNamespace(id=99, empty=False, media_group_id=7, video=True)]
        for end in (100, 101):
            with self.subTest(end=end), \
                 patch.object(history, "_safe_get_messages", AsyncMock(side_effect=[
                     history._PartialReadError(items, [100], ValueError("bad item")), asyncio.CancelledError()])), \
                 patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot, ref: int(ref))), \
                 patch.object(history.db, "get_all_settings", AsyncMock(return_value={"sync_video": "0"})), \
                 patch.object(history, "sync_single_message", AsyncMock(return_value="sent_mapped")) as send, \
                 patch.object(history.run, "interval", AsyncMock()):
                await history.process_master_sync("api", "user", "-1001", str(-2000 - end), .5, 1, end, "")
                send.assert_not_awaited()
                rows = [r for r in await recovery.review_items() if r["target"] == str(-2000 - end)]
                self.assertEqual({r["id"] for r in rows}, {98, 99, 100})
                self.assertEqual(history.sync_state["result"]["status"], "failed" if end == 100 else "stopped")

    async def test_network_exhaustion_keeps_only_attempted_batch_for_recovery(self):
        from storage import recovery

        app = SimpleNamespace(get_messages=AsyncMock(side_effect=history.SyncNetworkRetryExhaustedError("offline")))
        with patch.object(history.bot_engine, "pyro_user_app", app), \
             patch.object(history, "resolve_chat_id", AsyncMock(side_effect=lambda bot, ref: int(ref))):
            await history.process_master_sync("api", "user", "-1001", "-1002", .5, 6, 205, "")
        app.get_messages.assert_awaited_once()
        self.assertEqual(history.sync_state["result"]["error"], "offline")
        self.assertEqual([r["id"] for r in await recovery.review_items()], list(range(6, 106)))

    async def test_single_topics_keeps_receipt_and_second_run_does_not_send(self):
        app = SimpleNamespace(copy_message=AsyncMock(side_effect=TypeError("Messages.__init__ missing topics")))
        msg = self.messages()[0]
        result = await history.sync_single_message("api", "user", app, app, 10, 20, msg, 0, False)
        self.assertEqual(result, "sent_unmapped")
        self.assertEqual((await database.get_message_delivery(10, 1, 20))["state"], "unconfirmed")
        again = await history.sync_single_message("api", "user", app, app, 10, 20, msg, 0, False)
        self.assertEqual(again, "sent_unmapped")
        self.assertEqual(app.copy_message.await_count, 1)
        self.assertFalse(await database.is_message_synced(10, 1, 20))

    async def test_group_partial_response_does_not_guess_mapping_and_blocks_resend(self):
        app = SimpleNamespace(send_media_group=AsyncMock(return_value=[SimpleNamespace(id=901)]))
        group = self.messages()
        result = await history.sync_media_group("api", "user", app, app, 10, 20, group, 0, False)
        self.assertEqual(result, "sent_unmapped")
        self.assertFalse(await database.is_message_synced(10, 1, 20))
        self.assertEqual((await database.get_message_delivery(10, 2, 20))["state"], "unconfirmed")
        again = await history.sync_media_group("api", "user", app, app, 10, 20, group, 0, False)
        self.assertEqual(again, "sent_unmapped")
        self.assertEqual(app.send_media_group.await_count, 1)

    async def test_clone_mapping_failure_never_retries_telegram_send(self):
        app = SimpleNamespace(send_media_group=AsyncMock(return_value=[SimpleNamespace(id=901), SimpleNamespace(id=902)]))
        group = self.messages()
        paths = []
        for msg in group:
            path = Path(self.temp.name) / f"{msg.id}.jpg"
            path.write_bytes(b"fake photo")
            paths.append(str(path))
        async def directly(coro, state):
            return await coro
        with patch.object(history, "_download_clone_media_item", AsyncMock(side_effect=paths)), \
             patch.object(history, "safe_execute", directly), \
             patch.object(history, "resolve_upload_target", AsyncMock(return_value={
                 "sender": "user", "client": app, "label": "test", "parse_mode": history.ParseMode.HTML})), \
             patch.object(database, "save_msg_mapping", AsyncMock(side_effect=sqlite3.OperationalError("disk I/O error"))):
            with self.assertRaises(history.SyncMappingPersistenceError):
                await history.sync_media_group("clone", "user", app, app, 10, 20, group, 0, False)
        self.assertEqual(app.send_media_group.await_count, 1)
        self.assertIsNotNone(await database.get_message_delivery(10, 1, 20))

    async def test_success_clears_receipt_and_force_is_explicit_override(self):
        await database.prepare_message_delivery(10, 20, [1])
        app = SimpleNamespace(copy_message=AsyncMock(return_value=SimpleNamespace(id=901)))
        result = await history.sync_single_message("api", "user", app, app, 10, 20, self.messages()[0], 0, True)
        self.assertEqual(result, "sent_mapped")
        self.assertEqual(await database.get_target_msg_id(10, 1, 20), 901)
        self.assertIsNone(await database.get_message_delivery(10, 1, 20))

    async def test_single_missing_id_is_persisted_as_unconfirmed(self):
        app = SimpleNamespace(copy_message=AsyncMock(return_value=None))
        result = await history.sync_single_message("api", "user", app, app, 10, 20, self.messages()[0], 0, False)
        self.assertEqual(result, "sent_unmapped")
        self.assertEqual((await database.get_message_delivery(10, 1, 20))["state"], "unconfirmed")
        self.assertEqual(app.copy_message.await_count, 1)

    async def test_clone_single_topics_never_retries_send(self):
        msg = SimpleNamespace(id=1, text=SimpleNamespace(html="text"), caption=None)
        app = SimpleNamespace(send_message=AsyncMock(side_effect=TypeError("Messages.__init__ missing topics")))
        result = await history.sync_single_message("clone", "user", app, app, 10, 20, msg, 0, False)
        self.assertEqual(result, "sent_unmapped")
        self.assertEqual(app.send_message.await_count, 1)
        self.assertEqual((await database.get_message_delivery(10, 1, 20))["state"], "unconfirmed")

    async def test_repeated_target_ids_do_not_create_false_mappings(self):
        app = SimpleNamespace(send_media_group=AsyncMock(return_value=[SimpleNamespace(id=901), SimpleNamespace(id=901)]))
        result = await history.sync_media_group("api", "user", app, app, 10, 20, self.messages(), 0, False)
        self.assertEqual(result, "sent_unmapped")
        self.assertFalse(await database.is_message_synced(10, 1, 20))
        self.assertEqual((await database.get_message_delivery(10, 1, 20))["state"], "unconfirmed")

    async def test_force_partial_group_and_log_failure_do_not_resend(self):
        app = SimpleNamespace(send_media_group=AsyncMock(return_value=[SimpleNamespace(id=901)]))
        with patch.object(database, "add_msg_log", AsyncMock(side_effect=sqlite3.OperationalError("log I/O error"))):
            with self.assertRaises(history.SyncDeliveryPendingError):
                await history.sync_media_group("api", "user", app, app, 10, 20, self.messages(), 0, True)
        self.assertEqual(app.send_media_group.await_count, 1)
        self.assertEqual((await database.get_message_delivery(10, 1, 20))["state"], "unconfirmed")


if __name__ == "__main__":
    unittest.main()
