"""程序入口：组装路由与静态资源，并启动服务；业务实现位于 web/。"""
import multiprocessing
import sys
if __name__ == "__main__":
    multiprocessing.freeze_support()
    if sys.argv[1:] == ["--filter-preview"]:
        from services.filter_rules import preview_worker
        preview_worker()
        raise SystemExit(0)

import asyncio
import json
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app_config import get_config
from app_paths import static_dir
from server_runtime import resolve_server_config, reuse_existing_instance_or_exit, should_auto_open_browser
from web import runtime
from web.request_origin import RequestOriginMiddleware
from web.routes import system, auth, logs, mappings, filters, sync

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

app = FastAPI(title="TG Channel Sync", lifespan=runtime.lifespan)
app.add_middleware(RequestOriginMiddleware)
app.mount("/static", StaticFiles(directory=str(static_dir())), name="static")
for module in (system, auth, logs, mappings, filters, sync):
    app.include_router(module.router)

def run_server():
    runtime.run_server(app)

if __name__ == "__main__":
    if "--bundle-smoke" in sys.argv:
        from services.bundle_smoke import run_bundle_smoke

        print(f"BUNDLE_SMOKE_OK {json.dumps(run_bundle_smoke(), ensure_ascii=False, sort_keys=True)}")
        raise SystemExit(0)

    startup_config = get_config()
    startup_server_cfg = resolve_server_config(startup_config["server"])
    startup_host = str(startup_server_cfg["host"])
    startup_port = int(startup_server_cfg["port"])
    startup_auto_open_browser = should_auto_open_browser(startup_server_cfg)
    if not reuse_existing_instance_or_exit(startup_host, startup_port, startup_auto_open_browser):
        raise SystemExit(0)

    run_server()
