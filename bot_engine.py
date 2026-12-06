"""Telegram 运行入口：装配兼容补丁、客户端服务与实时事件处理器。

业务方法从各自模块导出；客户端引用通过共享 state 读取，避免登录/重连后留下旧引用。
"""
import logging
from telegram_runtime.compat import _patch_pyrofork_messages_topics_default
_patch_pyrofork_messages_topics_default()
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
from telegram_runtime import state as _state
from telegram_runtime.compat import (
    _pyrofork_messages_topics_required,
)
from telegram_runtime.config import (
    _telegram_config,
    _proxy_config,
    build_proxy_url,
    has_bot_token,
    has_local_bot_api_server,
    has_user_api_credentials,
)
from telegram_runtime.bot_pool import (
    _build_bot_client,
    _build_upload_bot_pool,
    init_bot_client,
    close_bot_client,
    get_upload_bot_count,
    is_bot_client,
    is_using_local_bot_api,
    should_upload_via_bot,
    _reset_window_if_needed,
    _window_reset_at,
    parse_retry_after_seconds,
    should_disable_upload_bot_for_error,
    describe_upload_bot,
    acquire_upload_bot,
    note_upload_success,
    mark_upload_bot_cooldown,
    disable_upload_bot,
)
from telegram_runtime.user_auth import (
    describe_user_client,
    init_user_client,
    _dispose_client,
    _clear_user_auth_state,
    get_send_code_cooldown_seconds,
    _finalize_user_client,
    _discard_user_client,
    _begin_user_account_change,
    start_user_client_if_authorized,
    get_user_auth_status,
    begin_user_auth,
    complete_user_auth,
    complete_user_password,
    cancel_user_auth,
    switch_user_account,
    close_user_client,
)
from sync_worker.realtime.bot_media import (
    get_chat_name,
    get_msg_type,
    _realtime_sync_options,
    _realtime_needs_reupload,
    _get_aiogram_media_object,
    _build_realtime_download_path,
    _download_realtime_media,
    _send_realtime_text_with_identity,
    _realtime_should_fallback_to_user,
    _resolve_realtime_upload_target,
    _send_realtime_media_via_user,
    _send_realtime_media_group_via_user,
    _send_realtime_media_upload,
    _send_realtime_media_group_upload,
    has_realtime_media_spoiler,
)
from sync_worker.realtime.bot_events import (
    _debug_terminal_logs_enabled,
    _message_preview,
    is_type_allowed,
    _queue_realtime_media_group,
    _flush_realtime_media_group_after_delay,
    _process_realtime_media_group,
    handle_new_post,
    debug_log_bot_message,
    handle_edited_post,
)


def _public_channel_peer(source_ref: str):
    from sync_worker.realtime.public_poller import public_channel_peer

    return public_channel_peer(source_ref)


async def get_public_channel_last_message_id(source_ref: str) -> int:
    from sync_worker.realtime.public_poller import get_public_channel_last_message_id as get_last_message_id

    return await get_last_message_id(_state.pyro_user_app, source_ref)


async def poll_public_user_channel_mappings():
    from sync_worker.realtime.public_poller import poll_public_user_channel_mappings as poll_mappings

    return await poll_mappings(lambda: _state.aiogram_bot, lambda: _state.pyro_user_app)


# 兼容现有工作器读取 bot_engine.aiogram_bot / pyro_user_app / dp 的入口。
def __getattr__(name):
    if name in ('MEDIA_GROUP_FLUSH_DELAY_SECONDS', 'MSG_TYPES', 'REALTIME_REUPLOAD_TYPES', 'RETRY_AFTER_RE', 'aiogram_bot', 'bot_api_mode', 'dp', 'media_group_cache', 'media_group_tasks', 'pyro_user_app', 'upload_bot_rr_index', 'upload_bots', 'user_auth_state'):
        return getattr(_state, name)
    raise AttributeError(name)
