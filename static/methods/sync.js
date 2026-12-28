// 历史任务提交与浏览器内的任务预设。
(() => {
  const api = window.TgcsApi;
  const syncParamKeys = ['mode', 'sender', 'source_topic_id', 'target_topic_id', 'source_topic_title', 'target_topic_title', 'source_id', 'target_id', 'start_id', 'end_id', 'json_path', 'json_source_username', 'json_media_group_window_seconds', 'delay', 'force_send', 'hash_perturb', 'clone_fallback_to_user', 'target_type'];
  function cleanSyncParams(value) {
    if (!value || !['api', 'json', 'clone'].includes(value.mode)) return null;
    const source_type = ['saved', 'private'].includes(value.source_type) ? value.source_type : 'channel';
    return {source_type, source_topic_id:0, target_topic_id:0, source_topic_title:'', target_topic_title:'', ...Object.fromEntries(syncParamKeys.filter(key => typeof value[key] === 'string' || (typeof value[key] === 'number' && Number.isFinite(value[key]))).map(key => [key, value[key]]))};
  }
  const syncMethods = {
    loadSyncPresets() {
      try {
        const saved = JSON.parse(localStorage.getItem('tgcs-sync-presets-v1')) || [];
        this.syncPresets = saved.map(item => ({name:item.name, params:cleanSyncParams(item.params)}))
          .filter(item => typeof item.name === 'string' && item.params);
      } catch (_) { this.syncPresets = []; }
    },
    persistSyncPresets(presets) {
      try {
        localStorage.setItem('tgcs-sync-presets-v1', JSON.stringify(presets));
        this.syncPresets = presets;
        return true;
      } catch (error) {
        this.showToast('无法保存预设，请检查浏览器存储设置', 'error');
        return false;
      }
    },
    saveSyncPreset(name) {
      if (this.syncStarting || this.syncStatus.is_syncing) return;
      name = name.trim();
      if (!name) return;
      const preset = {name, params:{...cleanSyncParams(this.syncForm), force_send:'0'}};
      const presets = [...this.syncPresets];
      const index = presets.findIndex(item => item.name === name);
      if (index < 0) presets.push(preset); else presets[index] = preset;
      if (this.persistSyncPresets(presets)) {
        this.showToast('预设已保存');
        return true;
      }
    },
    loadSyncPreset(name) {
      if (this.syncStarting || this.syncStatus.is_syncing) return;
      const preset = this.syncPresets.find(item => item.name === name);
      if (!preset) return;
      Object.assign(this.syncForm, preset.params, {force_send:'0'});
      this.showToast('已填入预设，请核对后开始');
    },
    deleteSyncPreset(name) {
      if (this.syncStarting || this.syncStatus.is_syncing) return;
      if (this.persistSyncPresets(this.syncPresets.filter(item => item.name !== name))) this.showToast('预设已删除');
    },
    loadLastSyncParams() {
      try { this.lastSyncParams = cleanSyncParams(JSON.parse(localStorage.getItem('tgcs-last-sync-v1'))); }
      catch (_) { this.lastSyncParams = null; }
    },
    rememberSyncParams(form) {
      this.lastSyncParams = cleanSyncParams(form);
      try { localStorage.setItem('tgcs-last-sync-v1', JSON.stringify(this.lastSyncParams)); } catch (_) {}
    },
    restoreLastSyncParams() {
      if (!this.lastSyncParams || this.syncStarting || this.syncStatus.is_syncing) return;
      Object.assign(this.syncForm, this.lastSyncParams, { force_send: '0' });
      this.showToast('已填入上次的内容；默认跳过已同步的消息，请核对后开始');
    },
    clearLastSyncParams() {
      this.lastSyncParams = null;
      try { localStorage.removeItem('tgcs-last-sync-v1'); } catch (_) {}
    },
    async startSync(form, retry = null) {
      if (this.connectionState !== "connected") return "连接尚未恢复，请等待状态更新后再启动";
      if (this.syncStarting || this.syncStatus.is_syncing) return "任务正在启动或运行中";
      this.syncStarting = true;
      try {
        const submitted = { ...form };
        if (retry) submitted.force_send = "0";
        const payload = api.buildFormData(submitted, {
          valueTransform(value, key) {
            return value || (key === "start_id" || key === "end_id" || key.endsWith("_topic_id") ? "0" : "");
          },
        });
        if (retry) payload.set("retry_selection", JSON.stringify(retry));
        api.ensureSuccess(await api.postForm("/api/start_sync", payload), "开始同步失败");
        this.syncStatus = {is_syncing:true, starting:true, mode:submitted.mode, params:submitted, current:0, total:0};
        if (!retry) this.rememberSyncParams(submitted);
        return "";
      } catch (error) {
        return error.message || "开始同步失败";
      } finally {
        this.syncStarting = false;
      }
    },
    async pauseSync(pause) {
      try {
        api.ensureSuccess(await api.postJson(pause ? "/api/pause_sync" : "/api/resume_sync", {}), "操作失败");
        if (this.syncStatus.is_syncing) this.syncStatus.pause_requested = pause;
      } catch (error) {
        this.handleApiError(error, "操作失败");
      }
    },
    async stopSync() {
      if (this.connectionState !== "connected") return this.showToast("当前连接已中断，无法确认任务状态，请先恢复连接");
      this.stopping = true;
      try {
        api.ensureSuccess(await api.postJson("/api/stop_sync", {}), "停止同步失败");
      } catch (error) {
        this.stopping = false;
        this.handleApiError(error, "停止同步失败");
      }
    },
  };

  (window.TgcsMethodGroups ||= {}).syncMethods = syncMethods;
})();
