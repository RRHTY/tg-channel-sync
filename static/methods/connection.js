// SSE 连接、日志列表与服务重启；保留游标去重和阅读位置。
(() => {
  const api = window.TgcsApi;
  const { mergeLogs } = window.TgcsLogList;
  const translateMessage = (text) => window.TgcsI18n ? window.TgcsI18n.translateMessage(text) : text;
  const serverAndLogMethods = {
    waitForServerReady() {
      if (this.restartPolling) clearInterval(this.restartPolling);
      this.restartPolling = setInterval(async () => {
        try {
          const res = await api.requestRaw("/api/app_info", { cache: "no-store" });
          if (!res.ok) return;
          clearInterval(this.restartPolling);
          this.restartPolling = null;
          window.location.reload();
        } catch (_) {}
      }, 1000);
    },
    isPanelNearBottom(panel, threshold = 24) {
      if (!panel || !panel.getClientRects().length) return false;
      return panel.scrollHeight - panel.scrollTop - panel.clientHeight <= threshold;
    },
    scrollLogsToBottom(options = {}) {
      const { sys = true, msg = true } = options;
      const sysPanel = document.getElementById("sys-log-panel");
      const msgPanel = document.getElementById("msg-log-panel");
      if (sys && sysPanel?.getClientRects().length) {
        sysPanel.scrollTop = sysPanel.scrollHeight;
        this.workspaceLogsOpened = true;
      }
      if (msg && msgPanel?.getClientRects().length) {
        msgPanel.scrollTop = msgPanel.scrollHeight;
        this.workspaceLogsOpened = true;
      }
    },
    setupSSE() {
      this.serverAction = "";
      if (this.sseConnection) this.sseConnection.close();
      this.connectionState = "connecting";
      const source = new EventSource("/api/stream");
      this.sseConnection = source;
      let lastEventAt = Date.now();
      source.onerror = () => {
        if (this.sseConnection === source) this.connectionState = "reconnecting";
      };
      source.onopen = async () => {
        if (this.sseConnection !== source) return;
        this.connectionState = "connecting";
        try {
          if (!this.bootstrapReady) await this.bootstrap();
          else await Promise.all([this.loadSystemLogs(), this.loadMessageLogs(), this.loadUserAuthStatus()]);
        } catch (error) {
          if (this.sseConnection !== source) return;
          this.connectionState = "reconnecting";
          source.close();
          this.handleApiError(error, "重连后加载页面数据失败");
        }
      };
      source.onmessage = (event) => {
        if (this.sseConnection !== source) return;
        let data;
        try {
          data = JSON.parse(event.data);
          if (!data || typeof data !== "object") throw new Error("Invalid event");
        }
        catch (_) { this.connectionState = "reconnecting"; source.close(); return; }
        lastEventAt = Date.now();
        const sysPanel = document.getElementById("sys-log-panel");
        const msgPanel = document.getElementById("msg-log-panel");
        const shouldFollowSys = this.isPanelNearBottom(sysPanel);
        const shouldFollowMsg = this.isPanelNearBottom(msgPanel);
        if (data.status) {
          this.lastStatusAt = Date.now();
          if (this.bootstrapReady) this.connectionState = "connected";
          if (this.stopping && !data.status.is_syncing) this.stopping = false;
          // 校验期间服务端暂时占用任务槽，原表单保持可见，提交错误可原地修正。
          if (!data.status.starting) {
            this.syncStatus = data.status;
            if (data.status.is_syncing) this.syncModeFromStatus(data.status);
          }
        }
        if (data.app_info) this.appInfo = data.app_info;
        if (data.user_auth) {
          this.userAuthRevision = (this.userAuthRevision || 0) + 1;
          if (this.userAuth?.user?.id !== data.user_auth.user?.id) window.TgcsUi?.clearChatTitles?.();
          this.userAuth = data.user_auth;
          this.sendCodeCooldown = this.userAuth.send_code_cooldown || 0;
          this.updateUserAuthLabel();
        }
        if (data.sys_logs) this.sysLogs = mergeLogs(this.logRetention?.system, this.sysLogs, data.sys_logs);
        if (data.msg_logs) this.msgLogs = mergeLogs(this.logRetention?.message, this.msgLogs, data.msg_logs);
        this.$nextTick(() => this.scrollLogsToBottom({ sys: shouldFollowSys, msg: shouldFollowMsg }));
      };
      if (this.connectionTimer) clearInterval(this.connectionTimer);
      this.connectionTimer = setInterval(() => {
        if (this.serverAction || this.sseConnection !== source) return;
        if (source.readyState === 2 || Date.now() - lastEventAt > 15000) this.setupSSE();
      }, 5000);
    },
    async fetchAppInfo() {
      this.appInfo = api.ensureSuccess(await api.getJson("/api/app_info"), "加载应用状态失败");
    },
    async loadSystemLogs() {
      const request = this.sysLogRequest = (this.sysLogRequest || 0) + 1;
      const before = new Set(this.sysLogs.map(item => item.id));
      const rows = api.ensureSuccess(await api.getJson("/api/logs/system"), "加载系统日志失败");
      if (request !== this.sysLogRequest) return;
      this.sysLogs = mergeLogs(this.logRetention?.system, rows, this.sysLogs.filter(item => !before.has(item.id)));
      this.$nextTick(() => this.scrollLogsToBottom({ sys: true, msg: false }));
    },
    async loadMessageLogs() {
      const request = this.msgLogRequest = (this.msgLogRequest || 0) + 1;
      const before = new Set(this.msgLogs.map(item => item.id));
      const rows = api.ensureSuccess(await api.getJson("/api/logs/message"), "加载消息日志失败");
      if (request !== this.msgLogRequest) return;
      this.msgLogs = mergeLogs(this.logRetention?.message, rows, this.msgLogs.filter(item => !before.has(item.id)));
      this.$nextTick(() => this.scrollLogsToBottom({ sys: false, msg: true }));
    },
    exportSystemLogs() {
      window.open("/api/logs/system/export", "_blank", "noopener");
    },
    exportMessageLogs() {
      window.open("/api/logs/message/export", "_blank", "noopener");
    },
    async clearSystemLogs() {
      if (!window.confirm(translateMessage("确认清理系统日志吗？"))) return;
      try {
        const res = api.ensureSuccess(await api.deleteJson("/api/logs/system"), "清理系统日志失败");
        this.sysLogs = [];
        this.sysLogRequest = (this.sysLogRequest || 0) + 1;
        this.showToast(res.message);
        this.$nextTick(() => this.scrollLogsToBottom());
      } catch (error) {
        this.handleApiError(error, "清理系统日志失败");
      }
    },
    async clearMessageLogs() {
      if (!window.confirm(translateMessage("确认清理消息日志吗？"))) return;
      try {
        const res = api.ensureSuccess(await api.deleteJson("/api/logs/message"), "清理消息日志失败");
        this.msgLogs = [];
        this.msgLogRequest = (this.msgLogRequest || 0) + 1;
        this.showToast(res.message);
        this.$nextTick(() => this.scrollLogsToBottom());
      } catch (error) {
        this.handleApiError(error, "清理消息日志失败");
      }
    },
    async restartServer() {
      if (this.serverAction) return;
      if (!window.confirm(translateMessage("确认重启服务吗？"))) return;
      this.serverAction = "restart";
      try {
        const res = api.ensureSuccess(await api.postJson("/api/server/restart", {}), "重启服务失败");
        this.showToast(res.message);
        if (this.sseConnection) this.sseConnection.close();
        this.connectionState = "reconnecting";
        this.sseConnection = null;
        this.waitForServerReady();
      } catch (error) {
        this.serverAction = "";
        this.handleApiError(error, "重启服务失败");
      }
    },
    async stopServer() {
      if (this.serverAction) return;
      if (!window.confirm(translateMessage("确认关闭服务吗？"))) return;
      this.serverAction = "stop";
      try {
        const res = api.ensureSuccess(await api.postJson("/api/server/stop", {}), "关闭服务失败");
        this.showToast(res.message);
        if (this.sseConnection) this.sseConnection.close();
        this.connectionState = "offline";
        this.sseConnection = null;
      } catch (error) {
        this.serverAction = "";
        this.handleApiError(error, "关闭服务失败");
      }
    },
  };

  (window.TgcsMethodGroups ||= {}).serverAndLogMethods = serverAndLogMethods;
})();
