"""真实 SQLite 回执：明确 400 可重试，未知异常仍阻止重复发送。"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from pyrogram.errors import BadRequest

import database as db
from storage import state as db_state, connection, schema
from sync_worker.runtime import DeliveryGuard, SyncDeliveryPendingError
from sync_worker.rich_messages.bot_delivery import release_rejected_delivery


class RichDeliveryRejectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")
        self.original_db = db_state.DB_FILE
        self.dirs = patch.object(connection, "ensure_runtime_dirs", return_value=None)
        self.session = patch.object(schema, "pyrogram_user_session_base", return_value=Path(self.temp.name) / "no-session", create=True)
        self.dirs.start()
        self.session.start()
        await db.close_db()
        db_state.DB_FILE = str(Path(self.temp.name) / "receipts.db")
        await db.init_db()

    async def asyncTearDown(self):
        await db.close_db()
        db_state.DB_FILE = self.original_db
        self.session.stop()
        self.dirs.stop()
        self.temp.cleanup()

    async def test_definite_bot_or_user_rejection_releases_only_its_intent_and_can_retry(self):
        errors = [BadRequest("RICH_MESSAGE_UNSUPPORTED"), TelegramBadRequest(method=SendMessage(chat_id=-1002, text="QA"), message="refused")]
        await db.prepare_message_delivery(-1001, -1002, [99])
        for index, error in enumerate(errors, 1):
            with self.subTest(error=type(error).__name__):
                guard = DeliveryGuard(-1001, -1002, [index])
                with self.assertRaises(type(error)):
                    await guard.send(AsyncMock(side_effect=error))
                self.assertEqual((await db.get_message_delivery(-1001, index, -1002))["state"], "sending")
                await release_rejected_delivery(guard, error)
                self.assertIsNone(await db.get_message_delivery(-1001, index, -1002))
                sent = await DeliveryGuard(-1001, -1002, [index]).send(AsyncMock(return_value=55))
                self.assertEqual(sent, 55)
        self.assertIsNotNone(await db.get_message_delivery(-1001, 99, -1002))

    async def test_unknown_error_does_not_release_or_allow_another_send(self):
        guard = DeliveryGuard(-1001, -1002, [1])
        error = TimeoutError("timeout")
        with self.assertRaises(TimeoutError):
            await guard.send(AsyncMock(side_effect=error))
        await release_rejected_delivery(guard, error)
        self.assertIsNotNone(await db.get_message_delivery(-1001, 1, -1002))
        with self.assertRaises(SyncDeliveryPendingError):
            await DeliveryGuard(-1001, -1002, [1]).send(AsyncMock())
