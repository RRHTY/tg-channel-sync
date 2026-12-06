"""进程内唯一的客户端与运行状态。

客户端在初始化/验证成功后发布；Bot 轮换和相册缓存不能各自复制一份状态。
"""
import re
from aiogram import Dispatcher

aiogram_bot = None
pyro_user_app = None
upload_bots = []
bot_api_mode = "cloud"
dp = Dispatcher()
MEDIA_GROUP_FLUSH_DELAY_SECONDS = 2.0
media_group_cache = {}
media_group_tasks = {}
user_auth_state = {
    "client": None,
    "phone_number": "",
    "phone_code_hash": "",
    "awaiting_code": False,
    "awaiting_password": False,
    "password_hint": "",
    "send_code_available_at": 0.0,
}
upload_bot_rr_index = 0
RETRY_AFTER_RE = re.compile(r"retry after\s+(?P<seconds>\d+)", re.IGNORECASE)

MSG_TYPES = ["photo", "video", "animation", "audio", "voice", "sticker", "document"]
REALTIME_REUPLOAD_TYPES = {"photo", "video", "animation", "audio", "voice", "sticker", "document"}
