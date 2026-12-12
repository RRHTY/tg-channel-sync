"""数据库公共入口。

调用方继续通过 database 使用仓储方法；连接、迁移、映射、投递、日志和规则
各由 storage/ 下的模块负责。测试替换依赖时应定位到相应实现模块。
"""
from storage.connection import (
    _ensure_db_context,
    _configure_connection,
    _get_connection,
    close_db,
    _run_in_db,
    _fetchall,
    _fetchone,
    _execute,
    _executemany,
)
from storage.schema import (
    _migrate_channel_mappings,
    _migrate_message_mappings,
    _ensure_supporting_tables,
    _seed_default_settings,
    _read_legacy_saved_owner,
    _freeze_legacy_saved_owner,
    init_db,
)
from storage.accounts import (
    dialog_scope,
    get_mapping_owner_id,
    clear_saved_message_account,
    _delivery_owner_id,
    _require_saved_owner,
    bind_saved_message_account,
)
from storage.mappings import (
    add_channel_mapping,
    delete_channel_mapping,
    has_channel_mapping,
    is_channel_mapping_enabled,
    update_channel_mapping,
    would_create_channel_mapping_cycle,
    get_target_channels,
    get_target_channel_mappings,
    get_all_channel_mappings,
    get_public_user_mapping_groups,
    update_public_user_poll_position,
)
from storage.deliveries import (
    get_dialog_output_ids,
    MessageDeliveryPendingError,
    save_msg_mapping,
    get_message_sender_identity,
    prepare_message_delivery,
    get_message_delivery,
    mark_message_delivery_unconfirmed,
    release_message_delivery,
    get_target_msg_id,
    get_all_target_msg_mappings,
    is_message_synced,
    delete_message_mappings_for_target,
)
from storage.logs import (
    _append_log,
    _debug_terminal_logs_enabled,
    _terminal_log_level,
    _emit_terminal_log,
    get_log_retention_limit,
    add_log,
    add_sys_log,
    add_msg_log,
    get_sys_logs_after,
    get_recent_sys_logs,
    get_msg_logs_after,
    get_recent_msg_logs,
    get_all_sys_logs,
    get_all_msg_logs,
    clear_sys_logs,
    clear_msg_logs,
)
from storage.settings import (
    get_all_settings,
    update_settings,
    add_filter_rule,
    get_all_filter_rules,
    delete_filter_rule,
    _write_filter_rule,
    update_filter_rule,
    move_filter_rule,
    _get_compiled_filter_rules,
    apply_message_filters,
)
