"""数据库运行状态。连接、锁和事件循环绑定成组更换；过滤缓存随连接失效。

收藏夹账号只由 accounts 在验证后绑定，所有仓储读取同一份归属状态。
"""
import asyncio
import aiosqlite
from app_paths import database_file

DB_FILE = str(database_file())
LOG_RETENTION_LIMIT = 100
_db_conn: aiosqlite.Connection | None = None
_db_lock: asyncio.Lock | None = None
_db_loop: asyncio.AbstractEventLoop | None = None
_saved_message_account_id = 0
_compiled_filter_rules = None
