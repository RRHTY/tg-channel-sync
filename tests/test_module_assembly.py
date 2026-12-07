"""模块拆分后的装配契约：独立导入不成环，页面资源按声明顺序可用。"""
import shutil
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ModuleAssemblyTests(unittest.TestCase):
    def test_independent_imports_share_clients_and_register_handlers_once(self):
        # 每轮用新进程，避免已缓存的模块掩盖循环导入与重复注册。
        script = r'''
import importlib
import sys
importlib.import_module(sys.argv[1])
import bot_engine
from telegram_runtime import state
from sync_worker.realtime import bot_events
from sync_worker.core import links

assert bot_engine.dp is state.dp
for event, handler in (
    (state.dp.channel_post, bot_events.handle_new_post),
    (state.dp.message, bot_events.handle_bot_message),
    (state.dp.edited_message, bot_events.handle_group_edit),
    (state.dp.edited_channel_post, bot_events.handle_edited_post),
):
    assert [item.callback for item in event.handlers] == [handler]

for field in ('aiogram_bot', 'pyro_user_app'):
    replacement = object()
    setattr(state, field, replacement)
    assert getattr(bot_engine, field) is replacement
assert links.telegram_state is state
'''
        first_modules = (
            "bot_engine",
            "sync_worker.realtime.bot_events",
            "sync_worker.realtime.bot_media",
            "telegram_runtime.user_auth",
        )
        # 导入次序必须用独立进程验证；两路并行减少重复启动耗时，限制峰值内存。
        def check_import(first_module):
            return subprocess.run(
                [sys.executable, "-c", script, first_module],
                cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=30,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            for first_module, result in zip(first_modules, pool.map(check_import, first_modules)):
                with self.subTest(first_module=first_module):
                    self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node.js required")
    def test_page_loads_all_local_scripts_in_declared_order(self):
        script = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm');
let root, mounted, mixin;
const context = {
  window: {location: {hash: '#filters'}},
  Vue: {
    reactive: value => value,
    createApp(options) {
      root = options;
      return {mixin(value) {mixin = value;}, mount(selector) {mounted = selector;}};
    },
  },
};
vm.createContext(context);
const html = fs.readFileSync('static/index.html', 'utf8');
const scripts = [...html.matchAll(/<script src="\/(static\/[^"?]+)(?:\?[^" ]+)?"><\/script>/g)];
for (const [, file] of scripts) vm.runInContext(fs.readFileSync(file, 'utf8'), context, {filename: file});
assert.equal(mounted, '#app');
assert.equal(root.data().workspaceSection, 'filters');
assert.equal(typeof mixin.methods.$t, 'function');
const visited = new Set();
function checkComponent(component, name) {
  assert.ok(component && typeof component === 'object', `Missing component: ${name}`);
  if (visited.has(component)) return;
  visited.add(component);
  for (const [childName, child] of Object.entries(component.components || {})) checkComponent(child, childName);
}
checkComponent(root, 'root');
// 页面模板与生命周期实际使用的方法，必须在装配完成时可调用。
for (const name of ['bootstrap', 'navigateTo', 'setupSSE', 'saveSettingsPage', 'startSync', 'addMapping', 'addFilter', 'sendUserCode']) {
  assert.equal(typeof root.methods[name], 'function', name);
}
'''
        result = subprocess.run(
            [shutil.which("node"), "-e", script],
            cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
