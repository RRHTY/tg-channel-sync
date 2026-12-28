// 频道映射和过滤规则的 API 操作。
(() => {
  const api = window.TgcsApi;
  const ruleAndMappingMethods = {
    async loadMappings() {
      const result = api.ensureSuccess(await api.getJson("/api/mappings"), "加载自动同步失败");
      this.mappings = { mappings: result.mappings || [], grouped_mappings: result.grouped_mappings || [] };
    },
    async loadFilters() {
      this.filterRules = api.ensureSuccess(await api.getJson("/api/filter_rules"), "加载过滤规则失败");
    },
    async loadSettings() {
      const result = api.ensureSuccess(await api.getJson("/api/global_settings"), "加载类型配置失败");
      Object.keys(this.settings).forEach((key) => {
        if (result[key] !== undefined) this.settings[key] = result[key];
      });
    },
    async saveGlobalSettings() {
      try {
        const form = api.buildFormData(this.settings);
        const res = api.ensureSuccess(await api.postForm("/api/global_settings", form), "保存选择失败");
        this.showToast(res.message);
      } catch (error) {
        this.handleApiError(error, "保存选择失败");
      }
    },
    appendLocalSystemLog(message, level = "WARNING") {
      this.pushSystemNotice(message, level);
    },
    async addMapping(source, target, options = {}) {
      try {
        const form = api.buildFormData({ source_id: source, target_id: target, ...options });
        const res = api.ensureSuccess(await api.postForm("/api/mappings", form), "添加自动同步失败");
        if (res.message) this.showToast(res.message);
        await this.loadMappings();
        return true;
      } catch (exc) {
        this.handleApiError(exc, "添加自动同步失败");
        return false;
      }
    },
    async updateMapping(item, changes) {
      try {
        const suffix = item.rule_id ? "?rule_id="+item.rule_id : "";
        api.ensureSuccess(await api.requestJson(`/api/mappings/${item.source_id}/${item.target_id}${suffix}`, { method: "PATCH", json: changes }), "保存映射失败");
        await this.loadMappings();
        return true;
      } catch (error) {
        this.handleApiError(error, "保存映射失败");
        return false;
      }
    },
    useMapping(item) {
      if (this.syncStatus.is_syncing || this.syncStarting) return this.showToast("请等待当前任务结束");
      Object.assign(this.syncForm, { mode: "api", start_id:"", end_id:"",
        source_topic_id:item.source_topic_id || 0, target_topic_id:item.target_topic_id || 0,
        source_topic_title:item.source_topic_title || "", target_topic_title:item.target_topic_title || "", source_type: item.source_type || "channel",
        source_id: item.source_type === "saved" ? "" : String(item.source_id),
        target_id: item.target_type === "saved" ? "" : String(item.target_id), target_type: item.target_type, force_send: "0" });
      this.selectWorkspace("history");
      this.$nextTick(() => {
        document.querySelector("#history-sync .sync-range input")?.focus({ preventScroll: true });
      });
      this.showToast("已填入源和目标，请检查范围后启动");
    },
    async deleteMapping(sourceId, targetId, ruleId) {
      try {
        let suffix = targetId !== undefined ? `?target_id=${encodeURIComponent(targetId)}` : "";
        if(ruleId) suffix += "&rule_id=" + ruleId;
        const res = api.ensureSuccess(await api.deleteJson(`/api/mappings/${sourceId}${suffix}`), "删除自动同步失败");
        if (res.message) this.showToast(res.message);
        await this.loadMappings();
      } catch (exc) {
        this.handleApiError(exc, "删除自动同步失败");
      }
    },
    async addFilter(rule) {
      if (this.filterSaving) return;
      this.filterSaving = true;
      const submittedRule = { ...rule };
      try {
        const form = api.buildFormData(submittedRule);
        const res = api.ensureSuccess(await api.postForm("/api/filter_rules", form), "添加过滤规则失败");
        if (res.message) this.showToast(res.message);
        await this.loadFilters();
        this.newFilter = {
          rule_type: submittedRule.rule_type,
          pattern: "",
          replacement: "",
          is_case_sensitive: submittedRule.is_case_sensitive,
        };
      } catch (error) {
        this.handleApiError(error, "添加过滤规则失败");
      } finally {
        this.filterSaving = false;
      }
    },
    async deleteFilter(id) {
      return this.mutateFilter(() => api.deleteJson(`/api/filter_rules/${id}`));
    },
    async updateFilter(id, changes) {
      return this.mutateFilter(() => api.requestJson(`/api/filter_rules/${id}`, {method:'PATCH', json:changes}));
    },
    async moveFilter(id, direction) {
      return this.mutateFilter(() => api.postJson(`/api/filter_rules/${id}/move`, {direction}));
    },
    async mutateFilter(action) {
      if (this.filterSaving) return false;
      this.filterSaving = true;
      try {
        api.ensureSuccess(await action(), '更新过滤规则失败');
        await this.loadFilters();
        return true;
      } catch (error) {
        this.handleApiError(error, '更新过滤规则失败');
        return false;
      } finally {
        this.filterSaving = false;
      }
    },
  };

  (window.TgcsMethodGroups ||= {}).ruleAndMappingMethods = ruleAndMappingMethods;
})();
