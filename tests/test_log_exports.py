from storage import connection as db_connection
from storage import logs as db_logs
from storage import schema as db_schema
from storage import state as db_state
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database
from web.routes import logs as api_logs


class LogExportTests(unittest.IsolatedAsyncioTestCase):
    async def test_home_logs_use_each_configured_retention_limit(self):
        with patch.object(db_logs, 'get_config', return_value={'sync': {
            'system_log_retention_limit': 1000, 'message_log_retention_limit': 5000,
        }}):
            await database._executemany('INSERT INTO message_logs (action, detail) VALUES (?, ?)',
                                       [('SEND', str(i)) for i in range(348)], commit=True)
            self.assertEqual(len(await api_logs.get_message_logs()), 348)
            await database._executemany('INSERT INTO message_logs (action, detail) VALUES (?, ?)',
                                       [('SEND', str(i)) for i in range(5000)], commit=True)
            await database._executemany('INSERT INTO system_logs (level, message) VALUES (?, ?)',
                                       [('INFO', str(i)) for i in range(1100)], commit=True)
            messages, systems = await api_logs.get_message_logs(), await api_logs.get_system_logs()
            self.assertEqual(len(messages), 5000)
            self.assertEqual(len(systems), 1000)
            self.assertEqual([row['id'] for row in messages], list(range(349, 5349)))
            self.assertEqual([row['id'] for row in systems], list(range(101, 1101)))

    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")
        self.db_path = Path(self.temp_dir.name) / "data.db"
        self.original_db_file = db_state.DB_FILE
        self.original_ensure_dirs = db_connection.ensure_runtime_dirs
        self.session_patch = patch.object(db_schema, "pyrogram_user_session_base", return_value=Path(self.temp_dir.name) / "fake-session", create=True)
        self.session_patch.start()
        database.clear_saved_message_account()
        self.original_main_db = api_logs.db
        db_state.DB_FILE = str(self.db_path)
        db_connection.ensure_runtime_dirs = lambda: self.db_path.parent.mkdir(parents=True, exist_ok=True)
        api_logs.db = database
        await database.close_db()
        await database.init_db()

    async def asyncTearDown(self):
        await database.close_db()
        db_state.DB_FILE = self.original_db_file
        db_connection.ensure_runtime_dirs = self.original_ensure_dirs
        database.clear_saved_message_account()
        self.session_patch.stop()
        api_logs.db = self.original_main_db
        self.temp_dir.cleanup()

    async def test_export_system_logs_returns_full_txt(self):
        await database.add_sys_log("INFO", "first line")
        await database.add_sys_log("WARNING", "second line")

        response = await api_logs.export_system_logs()
        body = response.body.decode("utf-8")

        self.assertEqual(response.media_type, "text/plain; charset=utf-8")
        self.assertIn('attachment; filename="system-logs-', response.headers["Content-Disposition"])
        self.assertIn("[INFO] first line", body)
        self.assertIn("[WARNING] second line", body)
        self.assertLess(body.index("first line"), body.index("second line"))

    async def test_export_message_logs_returns_full_txt(self):
        await database.add_msg_log("MAP", "first item")
        await database.add_msg_log("SEND", "second item")

        response = await api_logs.export_message_logs()
        body = response.body.decode("utf-8")

        self.assertEqual(response.media_type, "text/plain; charset=utf-8")
        self.assertIn('attachment; filename="message-logs-', response.headers["Content-Disposition"])
        self.assertIn("[MAP] first item", body)
        self.assertIn("[SEND] second item", body)
        self.assertLess(body.index("first item"), body.index("second item"))

