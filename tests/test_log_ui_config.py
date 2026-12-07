from frontend_assets import read_frontend_script
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class LogUiConfigTests(unittest.TestCase):
    def test_settings_panel_contains_log_retention_fields(self):
        content = read_frontend_script('app.js')

        self.assertIn("系统日志保留条数", content)
        self.assertIn("消息日志保留条数", content)
        self.assertIn("在终端显示调试日志", content)
        self.assertIn("导出可获取当前保留的全部日志", content)

    def test_home_page_binds_log_export_actions(self):
        content = (ROOT / "static" / "index.html").read_text(encoding="utf-8")

        self.assertIn('@export-sys-logs="exportSystemLogs"', content)
        self.assertIn('@export-msg-logs="exportMessageLogs"', content)

    def test_saved_messages_target_hides_channel_inputs(self):
        content = read_frontend_script('app.js')

        self.assertIn('v-if="!to_saved" v-model="target"', content)
        self.assertEqual(content.count('v-if="form.target_type !== \'saved\'"'), 2)

    def test_sync_options_are_available_without_expanding_a_panel(self):
        app_content = read_frontend_script('app.js')
        self.assertNotIn('更多选项', app_content)
        self.assertEqual(app_content.count('class="sync-options"'), 2)
        self.assertIn('每条消息间隔（秒）', app_content)
        self.assertIn('机器人无法读取或发送时，改用 Telegram 账号', app_content)

    def test_log_viewer_uses_one_switchable_panel(self):
        content = read_frontend_script('app.js')

        self.assertIn('activeKind:"system"', content)
        self.assertIn('class="log-switch"', content)
        self.assertIn('v-show="activeKind === \'system\'"', content)
        self.assertIn('v-show="activeKind === \'message\'"', content)

    def test_visual_system_has_keyboard_and_motion_accessibility(self):
        content = (ROOT / "static" / "app.css").read_text(encoding="utf-8")

        self.assertIn(":focus-visible", content)
        self.assertIn("prefers-reduced-motion: reduce", content)
        self.assertIn("@media (max-width: 640px)", content)

    def test_settings_exposes_live_theme_selection(self):
        app_content = read_frontend_script('app.js')
        methods_content = read_frontend_script('app-methods.js')
        index_content = (ROOT / "static" / "index.html").read_text(encoding="utf-8")

        for name in ("CLover", "Sakura Pop", "Mint Melody", "Starlight"):
            self.assertIn(name, app_content)
        self.assertIn('@preview-theme="applyTheme"', index_content)
        self.assertIn("applyTheme(theme, remember = false)", methods_content)
        self.assertIn("document.documentElement.dataset.theme", methods_content)
        self.assertIn("localStorage.setItem", methods_content)
        self.assertEqual(methods_content.count("this.applyTheme(this.configForm.app.theme, true)"), 2)
        self.assertIn("onThemeKeydown(event, index)", app_content)
        self.assertIn(":tabindex=\"config.app.theme === theme.id ? 0 : -1\"", app_content)

    def test_saved_theme_is_restored_before_styles_load(self):
        content = (ROOT / "static" / "index.html").read_text(encoding="utf-8")

        restore_script = content.index('localStorage.getItem("tgcs-theme")')
        stylesheet = content.index('rel="stylesheet"')
        self.assertLess(restore_script, stylesheet)
