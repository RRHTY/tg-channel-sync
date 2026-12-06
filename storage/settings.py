"""全局同步选项与过滤规则仓储；规则写入后失效已编译缓存。"""
from __future__ import annotations
import re
from services.filter_rules import validate_filter_rule
from services.filter_rules import compile_filter_regex as _compile_filter_regex
from services.filter_rules import apply_filter_rule as _apply_filter_rule
from storage import state
from storage.connection import (
    _run_in_db,
    _fetchall,
    _executemany,
)


async def get_all_settings() -> dict:
    rows = await _fetchall("SELECT setting_key, setting_value FROM global_settings")
    return {key: value for key, value in rows}


async def update_settings(settings: dict):
    rows = [(key, str(value)) for key, value in settings.items()]
    await _executemany(
        "INSERT OR REPLACE INTO global_settings (setting_key, setting_value) VALUES (?, ?)",
        rows,
        commit=True,
    )


async def add_filter_rule(rule_type: str, pattern: str, replacement: str = "", is_case_sensitive: int = 0):
    validate_filter_rule(rule_type, pattern, replacement, is_case_sensitive)
    await _write_filter_rule(
        "INSERT INTO filter_rules (rule_type, pattern, replacement, is_case_sensitive, position) "
        "SELECT ?, ?, ?, ?, COALESCE(MAX(position), 0) + 1 FROM filter_rules",
        (rule_type, pattern, replacement, is_case_sensitive),
    )


async def get_all_filter_rules() -> list:
    return await _fetchall("SELECT id, rule_type, pattern, replacement, is_case_sensitive, enabled, position FROM filter_rules ORDER BY position, id")


async def delete_filter_rule(rule_id: int):
    await _write_filter_rule("DELETE FROM filter_rules WHERE id = ?", (rule_id,))


async def _write_filter_rule(sql: str, params: tuple):
    async def action(conn):

        await conn.execute(sql, params)
        state._compiled_filter_rules = None
    await _run_in_db(action, commit=True)


async def update_filter_rule(rule_id: int, **changes):
    async def action(conn):

        row = await (await conn.execute(
            'SELECT rule_type, pattern, replacement, is_case_sensitive, enabled FROM filter_rules WHERE id = ?', (rule_id,)
        )).fetchone()
        if row is None:
            raise ValueError('过滤规则不存在')
        values = dict(zip(('rule_type', 'pattern', 'replacement', 'is_case_sensitive', 'enabled'), row))
        values.update(changes)
        if set(changes) != {'enabled'} or values['enabled']:
            validate_filter_rule(values['rule_type'], values['pattern'], values['replacement'], values['is_case_sensitive'])
        await conn.execute(
            'UPDATE filter_rules SET rule_type = ?, pattern = ?, replacement = ?, is_case_sensitive = ?, enabled = ? WHERE id = ?',
            (*values.values(), rule_id),
        )
        state._compiled_filter_rules = None
    await _run_in_db(action, commit=True)


async def move_filter_rule(rule_id: int, direction: str):
    async def action(conn):

        rows = await (await conn.execute('SELECT id, position FROM filter_rules ORDER BY position, id')).fetchall()
        ids = [row[0] for row in rows]
        if rule_id not in ids:
            raise ValueError('过滤规则不存在')
        index = ids.index(rule_id)
        neighbor = index + (-1 if direction == 'up' else 1)
        if 0 <= neighbor < len(rows):
            await conn.executemany('UPDATE filter_rules SET position = ? WHERE id = ?',
                                   [(rows[neighbor][1], rule_id), (rows[index][1], rows[neighbor][0])])
            state._compiled_filter_rules = None
    await _run_in_db(action, commit=True)


async def _get_compiled_filter_rules():
    async def action(conn):

        if state._compiled_filter_rules is None:
            rows = await (await conn.execute(
                'SELECT rule_type, pattern, replacement, is_case_sensitive FROM filter_rules WHERE enabled = 1 ORDER BY position, id'
            )).fetchall()
            compiled = []
            for rule_type, pattern, replacement, sensitive in rows:
                try:
                    compiled.append((rule_type, _compile_filter_regex(pattern, sensitive), replacement))
                except re.error:
                    continue
            state._compiled_filter_rules = compiled
        return state._compiled_filter_rules
    return await _run_in_db(action)


async def apply_message_filters(text_html: str, has_media: bool, file_name: str) -> tuple[bool, str]:
    del has_media
    new_text = text_html or ""
    for rule_type, regex, replacement in await _get_compiled_filter_rules():
        try:
            should_skip, new_text = _apply_filter_rule(rule_type, regex, replacement, new_text, file_name)
            if should_skip:
                return True, new_text
        except re.error:
            continue
    return False, new_text
