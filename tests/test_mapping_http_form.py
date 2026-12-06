"""直接送入 ASGI HTTP 表单，覆盖 FastAPI 参数解析而非只调用路由函数。"""
import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

from fastapi import FastAPI

from web import runtime
from web.routes import mappings


class MappingHttpFormTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.db = SimpleNamespace(
            has_channel_mapping=AsyncMock(return_value=False),
            would_create_channel_mapping_cycle=AsyncMock(return_value=False),
            add_channel_mapping=AsyncMock(), update_channel_mapping=AsyncMock(),
            add_sys_log=AsyncMock(),
        )
        bot = SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(title="test")))
        engine = SimpleNamespace(aiogram_bot=bot, pyro_user_app=SimpleNamespace(is_initialized=True))
        self.stack.enter_context(patch.object(mappings, "db", self.db))
        self.stack.enter_context(patch.object(runtime, "_get_loaded_or_patched_bot_engine", return_value=engine))
        self.stack.enter_context(patch.object(mappings, "resolve_mapping_source", AsyncMock(return_value=(-10010, "bot", ""))))
        self.app = FastAPI()
        self.app.include_router(mappings.router)

    async def post_form(self, fields):
        payload = urlencode(fields).encode()
        events = []

        async def receive():
            return {"type": "http.request", "body": payload, "more_body": False}

        async def send(event):
            events.append(event)

        await self.app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "scheme": "http", "method": "POST", "path": "/api/mappings",
            "raw_path": b"/api/mappings", "root_path": "", "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
            "server": ("test", 80), "client": ("test", 1),
        }, receive, send)
        status = next(event["status"] for event in events if event["type"] == "http.response.start")
        body = b"".join(event.get("body", b"") for event in events if event["type"] == "http.response.body")
        return status, json.loads(body)

    async def test_saved_target_accepts_empty_or_omitted_target_field(self):
        for target_fields in ({"target_id": ""}, {}):
            with self.subTest(target_fields=target_fields):
                self.db.add_channel_mapping.reset_mock()
                status, result = await self.post_form({"source_id": "-10010", "target_type": "saved", **target_fields})
                self.assertEqual(status, 200)
                self.assertEqual(result["status"], "success")
                saved = self.db.add_channel_mapping.await_args
                self.assertEqual(saved.args, (-10010, -1))
                self.assertEqual(saved.kwargs["realtime_sender"], "user")
                self.assertEqual(saved.kwargs["target_type"], "saved")

    async def test_empty_channel_target_still_fails_validation(self):
        status, result = await self.post_form({"source_id": "-10010", "target_id": "", "target_type": "channel"})
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "error")
        self.assertIn("频道引用为空", result["message"])
        self.db.add_channel_mapping.assert_not_awaited()
