// 读取和保存配置；日志上限只跟随已保存的配置。
(() => {
  const api = window.TgcsApi;
  const configMethods = {
    async loadSetupStatus() {
      this.setupStatus = api.ensureSuccess(await api.getJson("/api/setup/status"), "加载初始化状态失败");
    },
    async loadConfig() {
      this.configForm = api.ensureSuccess(await api.getJson("/api/config"), "加载配置失败");
      this.logRetention = { system: this.configForm.sync.system_log_retention_limit, message: this.configForm.sync.message_log_retention_limit };
      this.normalizeConfigForm();
      this.configForm.app.theme = this.applyTheme(this.configForm.app.theme, true);
    },
    async loadUserAuthStatus() {
      const revision = this.userAuthRevision || 0;
      const auth = api.ensureSuccess(await api.getJson("/api/user_auth/status"), "无法读取 Telegram 账号的登录状态");
      // A live update received while fetching is newer than this snapshot.
      if (revision !== (this.userAuthRevision || 0)) return;
      this.userAuth = auth;
      this.sendCodeCooldown = this.userAuth.send_code_cooldown || 0;
      this.updateUserAuthLabel();
    },
    async loadVersionInfo() {
      try {
        this.versionInfo = api.ensureSuccess(await api.getJson("/api/version", { cache: "no-store" }), "加载版本信息失败");
      } catch (_) {
        this.versionInfo = { status: "error", current_version: "unknown", latest_version: "", up_to_date: false, url: "https://github.com/RRHTY/tg-channel-sync" };
      }
    },
    async saveConfig(showToast = true) {
      this.configSaving = true;
      try {
        const payload = JSON.parse(JSON.stringify(this.configForm));
        payload.telegram.api_id = payload.telegram.api_id ? Number(payload.telegram.api_id) : 0;
        payload.telegram.extra_bot_tokens = (payload.telegram.extra_bot_tokens || "").split(/\r?\n|,/).map((v) => v.trim()).filter(Boolean);
        const res = api.ensureSuccess(await api.postJson("/api/config", payload), "保存配置失败");
        if (showToast) this.showToast(res.message);
        this.configForm = res.config;
        this.logRetention = { system: this.configForm.sync.system_log_retention_limit, message: this.configForm.sync.message_log_retention_limit };
        this.normalizeConfigForm();
        this.configForm.app.theme = this.applyTheme(this.configForm.app.theme, true);
        await this.loadSetupStatus();
        await this.loadUserAuthStatus();
        await Promise.all([this.loadSystemLogs(), this.loadMessageLogs()]);
        return res;
      } catch (error) {
        this.handleApiError(error, "保存配置失败");
        throw error;
      } finally {
        this.configSaving = false;
      }
    },
    async saveSetup(shouldRestart) {
      if (!this.configForm.telegram.bot_token) {
        this.showToast("BOT_TOKEN 为必填项");
        return;
      }
      await this.saveConfig(!shouldRestart);
      this.navigateTo("home");
      if (shouldRestart) await this.restartServer();
    },
    async saveSettingsPage(shouldRestart) {
      await this.saveConfig(true);
      if (shouldRestart) await this.restartServer();
    },
    async saveAndRestart() {
      await this.saveConfig(false);
      await this.restartServer();
    },
  };

  (window.TgcsMethodGroups ||= {}).configMethods = configMethods;
})();
