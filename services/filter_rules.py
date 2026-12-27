"""Shared Python-regex semantics and a bounded, disposable preview."""
import json
import subprocess
import sys
import re
import threading

_preview_lock = threading.Lock()


def compile_filter_regex(pattern, is_case_sensitive):
    return re.compile(pattern, 0 if is_case_sensitive else re.IGNORECASE)


def filter_rule_matches(rule_type, regex, text, file_name):
    if rule_type in {'drop', 'skip_media'}:
        return bool(regex.search(text) or (file_name and regex.search(file_name)))
    return rule_type in {'replace', 'replace_text'} and bool(text and regex.search(text))


def apply_filter_rule(rule_type, regex, replacement, text, file_name):
    if rule_type in {'drop', 'skip_media'}:
        return filter_rule_matches(rule_type, regex, text, file_name), text
    if rule_type in {'replace', 'replace_text'} and text:
        return False, regex.sub(replacement or '', text)
    return False, text


def validate_filter_rule(rule_type, pattern, replacement='', is_case_sensitive=0):
    if rule_type not in {'replace', 'replace_text', 'drop', 'skip_media'}:
        raise ValueError('无效的过滤规则类型')
    if not pattern or len(pattern) > 1000 or len(replacement) > 1000:
        raise ValueError('正则不可为空；正则和替换内容各限 1000 字符')
    if is_case_sensitive not in (0, 1):
        raise ValueError('大小写选项无效')
    try:
        regex = compile_filter_regex(pattern, is_case_sensitive)
        if rule_type in {'replace', 'replace_text'}:
            # Validate references against identical group metadata, never execute
            # the user's pattern: even matching an empty string can be expensive.
            names = {index: name for name, index in regex.groupindex.items()}
            safe_pattern = ''.join(f'(?P<{names[index]}>)' if index in names else '()' for index in range(1, regex.groups + 1))
            re.compile(safe_pattern).sub(replacement, '', count=1)
    except (re.error, IndexError, RecursionError, OverflowError) as exc:
        raise ValueError(f'正则或替换内容无效：{exc}') from exc
    return regex


def _preview_single(args):
    rule_type, pattern, replacement, sensitive, text, file_name = args
    regex = validate_filter_rule(rule_type, pattern, replacement, sensitive)
    dropped, result = apply_filter_rule(rule_type, regex, replacement, text, file_name)
    return {'dropped': dropped, 'matched': filter_rule_matches(rule_type, regex, text, file_name),
            'text': result[:8000]}


def preview_filter_rule(rule_type, pattern, replacement, sensitive, text, file_name, *, timeout=5):
    validate_filter_rule(rule_type, pattern, replacement, sensitive)
    if len(text) > 4000 or len(file_name) > 255:
        raise ValueError('预览文本限 4000 字符，文件名限 255 字符')
    return _run_preview("single", (rule_type, pattern, replacement, sensitive, text, file_name), timeout)


def _preview_chain(args):
    rules, text, file_name = args
    matched_ids = []
    dropped_id = None
    for rule_id, rule_type, pattern, replacement, sensitive, enabled, _ in rules:
        if not enabled:
            continue
        try:
            regex = compile_filter_regex(pattern, sensitive)
            matched = filter_rule_matches(rule_type, regex, text, file_name)
            dropped, text = apply_filter_rule(rule_type, regex, replacement, text, file_name)
        except re.error:
            continue
        if matched:
            matched_ids.append(rule_id)
        if dropped:
            dropped_id = rule_id
            break
    return {'dropped': dropped_id is not None, 'matched': bool(matched_ids), 'text': text[:8000],
            'matched_rule_ids': matched_ids, 'dropped_rule_id': dropped_id}


def preview_filter_chain(rules, text, file_name, *, timeout=5):
    if len(text) > 4000 or len(file_name) > 255:
        raise ValueError('预览文本限 4000 字符，文件名限 255 字符')
    return _run_preview("chain", (rules, text, file_name), timeout)


def _run_preview(target, args, timeout):
    if not _preview_lock.acquire(blocking=False):
        raise ValueError('另一个预览正在运行，请稍后重试')
    # 预览进程仅加载正则实现，不让 Windows spawn 重新初始化 Telegram 和 Web 模块。
    command = ([sys.executable, "--filter-preview"] if getattr(sys, "frozen", False)
               else [sys.executable, "-I", "-S", __file__])
    try:
        completed = subprocess.run(
            command, input=json.dumps([target, args]).encode(), capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode:
            raise ValueError("预览进程未能完成，请重试")
        result = json.loads(completed.stdout)
        if "error" in result:
            raise ValueError(result["error"])
        return result
    except subprocess.TimeoutExpired as exc:
        raise ValueError("正则预览超时，请简化表达式后重试") from exc
    finally:
        _preview_lock.release()


def preview_worker():
    try:
        target, args = json.load(sys.stdin.buffer)
        result = _preview_single(args) if target == "single" else _preview_chain(args)
    except Exception as exc:
        result = {"error": str(exc)}
    sys.stdout.buffer.write(json.dumps(result).encode())


if __name__ == "__main__":
    preview_worker()
