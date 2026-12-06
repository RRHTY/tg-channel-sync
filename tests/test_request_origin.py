"""以实际 ASGI 请求验证访问地址、浏览器来源和配置的 JSON 类型。"""
import asyncio
import json
import unittest
from contextlib import ExitStack
from copy import deepcopy
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, Form

from web import request_origin, runtime
from web.request_origin import RequestOriginMiddleware
from web.routes import system


class RequestOriginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.config = {"server": {"host": "127.0.0.1", "port": 8011, "allowed_hosts": []}}
        self.save = Mock(side_effect=lambda value: value)
        self.exit_server = Mock()
        for target, attribute, value in (
            (system, "get_config", lambda: deepcopy(self.config)),
            (system, "save_config", self.save),
            (system, "configure_terminal_logging", Mock()),
            (runtime, "_request_server_exit", self.exit_server),
            (runtime, "RESTART_REQUESTED", False),
            (runtime, "STOP_REQUESTED", False),
            (runtime, "SHUTDOWN_EVENT", asyncio.Event()),
            (system.db, "add_sys_log", AsyncMock()),
        ):
            self.stack.enter_context(patch.object(target, attribute, value))
        self.app = self.make_app()

    def make_app(self, config=None):
        app = FastAPI()
        app.add_middleware(RequestOriginMiddleware, server_config=config or self.config["server"])
        app.include_router(system.router)

        @app.post("/form")
        async def form(value: str = Form(...)):
            return {"value": value}

        mounted = FastAPI()

        @mounted.get("/probe")
        async def static_probe():
            return {"ok": True}

        app.mount("/static", mounted)
        return app

    async def request(self, *, app=None, method="GET", path="/api/config", host="127.0.0.1:8011", origin=None,
                      scheme="http", content_type=None, body=b"", extra_headers=()):
        headers = [(b"host", host.encode())] if host is not None else []
        if origin is not None:
            headers.append((b"origin", origin.encode()))
        if content_type:
            headers.append((b"content-type", content_type.encode()))
        headers.extend(extra_headers)
        events = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(event):
            events.append(event)

        await (app or self.app)({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "scheme": scheme, "method": method, "path": path, "raw_path": path.encode(),
            "root_path": "", "query_string": b"", "headers": headers,
            "server": ("127.0.0.1", 8011), "client": ("127.0.0.1", 1),
        }, receive, send)
        status = next(item["status"] for item in events if item["type"] == "http.response.start")
        payload = b"".join(item.get("body", b"") for item in events if item["type"] == "http.response.body")
        return status, json.loads(payload)

    async def test_loopback_cli_and_same_origin_browser(self):
        for host in ("127.0.0.1:8011", "localhost:8011", "[::1]:8011"):
            for origin in (None, "http://" + host):
                with self.subTest(host=host, origin=origin):
                    status, _ = await self.request(host=host, origin=origin)
                    self.assertEqual(status, 200)

    async def test_unlisted_or_ambiguous_host_is_rejected(self):
        for host in ("other.example:8011", "localhost:8012", "localhost", "0.0.0.0:8011", None,
                     "localhost:8011@other.example", "localhost:8011/path"):
            with self.subTest(host=host):
                self.assertEqual((await self.request(host=host))[0], 400)
        self.assertEqual((await self.request(extra_headers=[(b"host", b"localhost:8011")]))[0], 400)

    async def test_other_null_and_malformed_origins_are_rejected_before_config_save(self):
        for origin in ("https://other.example", "null", "", "http://localhost:8011", "https://127.0.0.1:8011",
                       "http://127.0.0.1:8012", "http://127.0.0.1:8011/", "http://127.0.0.1:8011\n"):
            with self.subTest(origin=origin):
                status, _ = await self.request(method="POST", origin=origin, content_type="text/plain", body=b"{}")
                self.assertEqual(status, 403)
        self.assertEqual((await self.request(origin="http://127.0.0.1:8011",
            extra_headers=[(b"origin", b"http://127.0.0.1:8011")]))[0], 403)
        self.save.assert_not_called()

    async def test_config_requires_json_but_accepts_charset(self):
        for content_type in (None, "text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
            with self.subTest(content_type=content_type):
                status, _ = await self.request(method="POST", content_type=content_type, body=b"{}")
                self.assertEqual(status, 415)
        self.save.assert_not_called()
        status, result = await self.request(method="POST", origin="http://127.0.0.1:8011",
            content_type="application/json; charset=utf-8", body=b'{"server":{"port":8022}}')
        self.assertEqual(status, 200)
        self.assertEqual(result["config"]["server"]["port"], 8022)
        self.save.assert_called_once()

    async def test_form_routes_remain_usable_from_same_origin(self):
        for origin, expected in (("http://127.0.0.1:8011", 200), (None, 200), ("https://other.example", 403)):
            with self.subTest(origin=origin):
                status, result = await self.request(method="POST", path="/form", origin=origin,
                    content_type="application/x-www-form-urlencoded", body=b"value=accepted")
                self.assertEqual(status, expected)
                if status == 200:
                    self.assertEqual(result, {"value": "accepted"})

    async def test_invalid_allowed_host_returns_clear_config_error(self):
        from app_config import _normalize_config
        self.save.side_effect = _normalize_config
        status, result = await self.request(method="POST", content_type="application/json",
            body=b'{"server":{"allowed_hosts":["*"]}}')
        self.assertEqual(status, 400)
        self.assertIn("server.allowed_hosts", result["detail"])

    async def test_cross_origin_cannot_restart_but_same_origin_can(self):
        status, _ = await self.request(method="POST", path="/api/server/restart", origin="https://other.example")
        await asyncio.sleep(0)
        self.assertEqual(status, 403)
        self.exit_server.assert_not_called()
        self.assertFalse(runtime.RESTART_REQUESTED)
        status, _ = await self.request(method="POST", path="/api/server/restart", origin="http://127.0.0.1:8011")
        await asyncio.sleep(0)
        self.assertEqual(status, 200)
        self.exit_server.assert_called_once()

    async def test_mounted_static_routes_are_also_checked(self):
        self.assertEqual((await self.request(path="/static/probe"))[0], 200)
        self.assertEqual((await self.request(path="/static/probe", host="other.example"))[0], 400)
        self.assertEqual((await self.request(path="/static/probe", origin="null"))[0], 403)

    async def test_explicit_proxy_and_vpn_addresses_match_port_and_scheme(self):
        app = self.make_app({"host": "0.0.0.0", "port": 8011,
            "allowed_hosts": ["sync.example.com", "100.64.0.2:8011", "[fd00::2]:8443", "localhost:18011"]})
        for host, scheme in (("sync.example.com", "https"), ("sync.example.com:443", "https"),
                             ("sync.example.com:80", "http"), ("100.64.0.2:8011", "http"),
                             ("[fd00:0:0:0:0:0:0:2]:8443", "https"), ("localhost:18011", "http")):
            with self.subTest(host=host, scheme=scheme):
                self.assertEqual((await self.request(app=app, host=host, scheme=scheme, origin=f"{scheme}://{host}"))[0], 200)
        for host in ("sync.example.com:8011", "100.64.0.2:8012", "[fd00::2]:8444", "random.example:8011"):
            with self.subTest(host=host):
                self.assertEqual((await self.request(app=app, host=host))[0], 400)
        self.assertEqual((await self.request(app=app, host="sync.example.com:443", scheme="https",
            origin="https://sync.example.com"))[0], 200)

    async def test_specific_bind_address_and_default_http_port(self):
        app = self.make_app({"host": "192.0.2.5", "port": 80})
        self.assertEqual((await self.request(app=app, host="192.0.2.5", origin="http://192.0.2.5:80"))[0], 200)
        self.assertEqual((await self.request(app=app, host="192.0.2.6"))[0], 400)
        app = self.make_app({"host": "::", "port": 8011})
        self.assertEqual((await self.request(app=app, host="[::1]:8011"))[0], 200)
        self.assertEqual((await self.request(app=app, host="[fd00::2]:8011"))[0], 400)

    async def test_forwarded_headers_do_not_authorize_host_or_origin(self):
        forwarded = [(b"x-forwarded-host", b"127.0.0.1:8011"), (b"x-forwarded-origin", b"http://127.0.0.1:8011")]
        self.assertEqual((await self.request(host="other.example:8011", extra_headers=forwarded))[0], 400)
        self.assertEqual((await self.request(origin="https://other.example", extra_headers=forwarded))[0], 403)

    async def test_allowlist_changes_apply_on_next_lifespan(self):
        async def lifespan_app(scope, receive, send):
            pass

        config = deepcopy(self.config)
        with patch.object(request_origin, "get_config", side_effect=lambda: deepcopy(config)), patch.dict("os.environ", {}, clear=True):
            middleware = RequestOriginMiddleware(lifespan_app)
            await middleware({"type": "lifespan"}, None, None)
            config["server"]["port"] = 8022
            self.assertIn(("localhost", 8011), middleware.allowed_hosts)
            await middleware({"type": "lifespan"}, None, None)
            self.assertIn(("localhost", 8022), middleware.allowed_hosts)
            self.assertNotIn(("localhost", 8011), middleware.allowed_hosts)

    async def test_dedicated_environment_port_is_used(self):
        with patch.object(request_origin, "get_config", return_value=self.config), patch.dict("os.environ", {"TG_SYNC_HOST": "0.0.0.0", "TG_SYNC_PORT": "9001"}, clear=True):
            app = FastAPI()
            app.add_middleware(RequestOriginMiddleware)
            app.include_router(system.router)
            self.assertEqual((await self.request(app=app, host="localhost:9001"))[0], 200)
            self.assertEqual((await self.request(app=app, host="localhost:8011"))[0], 400)

    def test_entry_point_installs_global_middleware(self):
        import main
        self.assertIn(RequestOriginMiddleware, [item.cls for item in main.app.user_middleware])

    async def test_allowlist_does_not_accept_wildcards_or_urls(self):
        for entry in ("*", "*.example.com", "https://sync.example.com", "user@sync.example.com"):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                await self.request(app=self.make_app({"host": "127.0.0.1", "port": 8011, "allowed_hosts": [entry]}))
