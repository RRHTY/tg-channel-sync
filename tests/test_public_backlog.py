import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sync_worker.realtime import public_poller


class PublicBacklogTests(unittest.IsolatedAsyncioTestCase):
    async def test_dialog_history_is_peer_scoped_and_keeps_album_across_pages(self):
        from sync_worker.clone.dialog_history import iter_dialog_history
        from sync_worker.runtime.result import SyncResult

        class User:
            async def get_chat_history(self, peer, *, offset_id, **options):
                ids = [11, 18, 23, 50] if offset_id == 10 else [50, 73, 89, 91]
                for mid in ids:
                    yield SimpleNamespace(id=mid, chat=SimpleNamespace(id=999 if mid == 18 else peer),
                        empty=False, service=None, photo=mid == 23, media_group_id="album" if mid in (50, 73) else None)

        with patch.dict("sync_worker.runtime.sync_state", {"stop_requested":False}):
            groups = [[m.id for m in g] async for g in iter_dialog_history(User(), 222, 10, 89,
                       {"sync_photo":"0"}, SyncResult())]
        self.assertEqual(groups, [[11], [50, 73], [89]])

    async def test_backlog_over_100_is_read_in_order_without_splitting_album(self):
        class User:
            async def get_chat_history(self, peer, limit, offset_id=0, **options):
                if offset_id:
                    self.options = options
                ids = range(offset_id, min(offset_id + limit, 261)) if offset_id else range(260, 260-limit, -1)
                for i in ids:
                    yield SimpleNamespace(id=i, media_group_id="album" if 109 <= i <= 112 else None)

        delivered = []
        group = {"source_id": -100123, "source_ref": "source", "last_polled_message_id": 10,
                 "mappings": [{"target_id": -100456}]}

        async def send(*args):
            delivered.append([m.id for m in args[4]])
            return "sent_mapped"

        async def advance(src, ref, mid, **kwargs):
            group["last_polled_message_id"] = mid

        user = User()
        with patch.dict("sync_worker.runtime.sync_state", {"is_syncing": False}), \
             patch.object(public_poller, "_process_public_target", send), \
             patch.object(public_poller.db, "is_channel_mapping_enabled", AsyncMock(return_value=True)), \
             patch.object(public_poller.db, "update_public_user_poll_position", advance):
            for _ in range(20):
                if not await public_poller.process_public_channel_mapping_group(None, user, group):
                    break
        self.assertEqual(user.options, {"offset": -100, "reverse": True})
        self.assertIn([109, 110, 111, 112], delivered)
        self.assertEqual([mid for batch in delivered for mid in batch], list(range(11, 261)))

    async def test_checkpoint_stays_put_when_history_read_fails(self):
        class User:
            async def get_chat_history(self, peer, limit=0, **kwargs):
                yield SimpleNamespace(id=260)
                raise RuntimeError("connection lost")

        with patch.dict("sync_worker.runtime.sync_state", {"is_syncing": False}), \
             patch.object(public_poller.db, "update_public_user_poll_position", AsyncMock()) as checkpoint:
            with self.assertRaisesRegex(RuntimeError, "connection lost"):
                await public_poller.process_public_channel_mapping_group(None, User(), {
                    "source_id": 1, "source_ref": "source", "last_polled_message_id": 10, "mappings": [],
                })
        checkpoint.assert_not_awaited()
