// 页面导航、提示与初始化编排。
(() => {
  const api = window.TgcsApi;
  const { mergeLogs } = window.TgcsLogList;
  const uiMethods = {
    syncModeFromStatus(status) {
      // 后台任务摘要始终取自服务端。只给刚刷新的空表单回填参数，保留其他标签页的草稿。
      if (status.params && !status.starting) {
        if (!this.syncForm.source_id && !this.syncForm.target_id && !this.syncForm.json_path) {
          Object.assign(this.syncForm, status.params, {force_send:'0'});
        }
        return;
      }
      const rawMode = String(status?.mode || "").trim().toLowerCase();
      if (rawMode === "api" || rawMode === "json" || rawMode === "clone") {
        this.syncForm.mode = rawMode;
      }
    },
    async bootstrap() {
      await Promise.all([
        this.loadConfig(),
        this.loadSetupStatus(),
        this.fetchAppInfo(),
        this.loadMappings(),
        this.loadFilters(),
        this.loadSettings(),
        this.loadUserAuthStatus(),
        this.loadSystemLogs(),
        this.loadMessageLogs(),
      ]);
      this.syncForm.delay = this.configForm.sync.default_delay || 5;
      this.syncForm.force_send = this.configForm.sync.force_send ? "1" : "0";
      this.syncForm.json_media_group_window_seconds = Number(this.syncForm.json_media_group_window_seconds || 3);
      if (this.syncStatus?.is_syncing) this.syncModeFromStatus(this.syncStatus);
      this.currentView = this.setupStatus.needs_setup ? "setup" : "home";
      if (this.currentView === "setup") this.workspaceLogsOpened = false;
      this.loadLastSyncParams();
      this.loadSyncPresets();
      this.bootstrapReady = true;
      if (this.currentView === "home" && this.workspaceSection !== "history") this.selectWorkspace(this.workspaceSection);
    },
    navButtonClass(view) {
      return this.currentView === view ? "nav-active" : "nav-idle";
    },
    applyTheme(theme, remember = false) {
      const supported = ["clover", "sakura", "mint", "starlight"];
      const normalized = supported.includes(String(theme || "").toLowerCase()) ? String(theme).toLowerCase() : "clover";
      document.documentElement.dataset.theme = normalized;
      if (remember) {
        try { localStorage.setItem("tgcs-theme", normalized); } catch (_) {}
      }
      return normalized;
    },
    navigateTo(view) {
      this.currentView = view;
      this.$nextTick(() => {
        if (view === "home" && this.isSinglePage && !this.workspaceLogsOpened) this.scrollLogsToBottom();
      });
    },
    selectWorkspace(section, locate = false) {
      if (!["history", "automatic", "filters", "logs"].includes(section)) return;
      this.workspaceSection = section;
      this.currentView = "home";
      history.replaceState(null, "", location.pathname + location.search + "#" + section);
      this.$nextTick(() => {
        const panel = document.getElementById("workspace-" + section);
        if (locate && this.isSinglePage) panel?.scrollIntoView({block:"start"});
        const heading = panel?.querySelector("h2");
        if (heading) {
          heading.tabIndex = -1;
          heading.focus({ preventScroll: true });
        }
        if (section === "logs" && !this.workspaceLogsOpened) {
          this.workspaceLogsOpened = true;
          this.scrollLogsToBottom();
        }
      });
    },
    showToast(msg, type = "info") {
      if (!msg) return;
      this.notice = { message: msg, type };
      if (this.noticeTimer) clearTimeout(this.noticeTimer);
      this.noticeTimer = setTimeout(() => {
        this.notice = { message: "", type: "info" };
        this.noticeTimer = null;
      }, 4000);
    },
    pushSystemNotice(message, level = "WARNING") {
      const locale = window.TgcsI18n?.state.language === "en" ? "en" : "zh-CN";
      const time = new Date().toLocaleString(locale, { hour12: false }).replace(/\//g, "-");
      this.sysLogs = mergeLogs(this.logRetention?.system, this.sysLogs, [{ id: `local-${Date.now()}`, time, level, msg: message }]);
      this.$nextTick(() => this.scrollLogsToBottom({ sys: true, msg: false }));
    },
    showAppError(message) {
      this.showToast(message, "error");
      this.pushSystemNotice(message, "ERROR");
    },
    handleApiError(error, fallbackMessage) {
      const message = api.getErrorMessage(error, fallbackMessage);
      this.showAppError(message);
      return message;
    },
    openSettings() {
      this.navigateTo("settings");
    },
    normalizeConfigForm() {
      const layout = String(this.configForm.app.page_layout || "single").trim().toLowerCase();
      this.configForm.app.page_layout = layout === "sidebar" ? "sidebar" : "single";
      if (!this.configForm.telegram.api_id) this.configForm.telegram.api_id = "";
      this.configForm.telegram.extra_bot_tokens = Array.isArray(this.configForm.telegram.extra_bot_tokens)
        ? this.configForm.telegram.extra_bot_tokens.join("\n")
        : (this.configForm.telegram.extra_bot_tokens || "");
    },
    updateUserAuthLabel() {
      const map = { initializing: "正在连接", idle: "未登录", awaiting_code: "等待验证码", awaiting_password: "等待两步验证", authorized: "已登录" };
      this.userAuth.status_label = map[this.userAuth.status] || this.userAuth.status || "未登录";
      this.sendCodeCooldown = Math.max(this.sendCodeCooldown || 0, this.userAuth.send_code_cooldown || 0);
    },
    startSendCodeTimer() {
      if (this.sendCodeTimer) clearInterval(this.sendCodeTimer);
      this.sendCodeTimer = setInterval(() => {
        if (this.sendCodeCooldown > 0) this.sendCodeCooldown -= 1;
      }, 1000);
    },
  };

  (window.TgcsMethodGroups ||= {}).uiMethods = uiMethods;
})();
