// 应用装配入口：注册页面组件、共享状态和生命周期，不放页面业务实现。
const { createApp } = Vue;
const { SetupWizard, StatusOverview, ChannelMapping, SyncPanel, LogViewer, SettingsPanel, GlobalFilters } = window.TgcsComponents;
const { ToastBanner, LanguageMenu } = window.TgcsUi;
const app = createApp({
  components:{ SetupWizard, StatusOverview, ChannelMapping, SyncPanel, LogViewer, SettingsPanel, GlobalFilters, ToastBanner, LanguageMenu },
  // 表单草稿、服务快照和 UI 状态在此初始化；业务方法由功能模块提供。
  data() {
    return {
      syncStarting: false,
      bootstrapReady: false,
      connectionState: "connecting",
      lastStatusAt: 0,
      connectionTimer: null,
      lastSyncParams: null,
      syncPresets: [],
      currentView: "home",
      workspaceSection: ["history", "automatic", "filters", "logs"].includes(window.location?.hash?.slice(1)) ? window.location.hash.slice(1) : "history",
      workspaceLogsOpened: false,
      appInfo: {
        bot: {},
        user: {}
      },
      mappings: {
        mappings: [],
        grouped_mappings: []
      },
      filterRules: [],
      filterSaving: false,
      newFilter: {
        rule_type: "replace",
        pattern: "",
        replacement: "",
        is_case_sensitive: 0
      },
      settings: {
        sync_text: "1",
        sync_photo: "1",
        sync_video: "1",
        sync_document: "1",
        sync_audio: "1",
        sync_voice: "1",
        sync_sticker: "1",
        sync_gif: "1"
      },
      configForm: {
        telegram: {
          bot_token: "",
          extra_bot_tokens: "",
          api_id: "",
          api_hash: "",
          bot_api_base_url: ""
        },
        proxy: {
          enabled: false,
          host: "127.0.0.1",
          port: 7897,
          username: "",
          password: ""
        },
        server: {
          host: "127.0.0.1",
          port: 8011,
          auto_open_browser: true
        },
        sync: {
          default_delay: 5,
          force_send: false,
          add_external_source_header: false,
          system_log_retention_limit: 1000,
          message_log_retention_limit: 5000,
          bot_upload_max_mb: 50,
          bot_rate_limit_enabled: false,
          bot_rate_limit_gb: 10,
          bot_rate_limit_window_hours: 24,
          bot_rate_limit_cooldown_minutes: 300,
          realtime_sender: "bot",
          realtime_fallback_to_user: true,
          realtime_hash_perturb: false
        },
        app: {
          portable_mode: true,
          log_level: "INFO",
          debug_terminal_logs: false,
          theme: "clover",
          page_layout: "single"
        }
      },
      setupStatus: {
        needs_setup: false
      },
      syncForm: {
        mode: "api",
        sender: "bot",
        source_id: "",
        source_type: "channel",
        source_topic_id: 0, target_topic_id: 0, source_topic_title: "", target_topic_title: "",
        target_id: "",
        start_id: "",
        end_id: "",
        json_path: "",
        json_source_username: "",
        json_media_group_window_seconds: 3,
        delay: 5,
        force_send: "0",
        hash_perturb: "0",
        clone_fallback_to_user: "1",
        target_type: "channel"
      },
      syncStatus: {
        is_syncing: false,
        mode: "",
        total: 0,
        current: 0,
        skipped: 0
      },
      userAuthRevision: 0,
      userAuth: {
        status: "initializing",
        status_label: "正在连接",
        awaiting_code: false,
        awaiting_password: false,
        phone_number: "",
        password_hint: "",
        send_code_cooldown: 0
      },
      versionInfo: {
        status: "idle",
        current_version: "",
        latest_version: "",
        up_to_date: false,
        url: "https://github.com/RRHTY/tg-channel-sync"
      },
      sendCodeCooldown: 0,
      sendCodeTimer: null,
      authSubmitting: false,
      stopping: false,
      serverAction: "",
      restartPolling: null,
      logRetention: null,
      sysLogs: [],
      msgLogs: [],
      sseConnection: null,
      configSaving: false,
      notice: {
        message: "",
        type: "info"
      },
      noticeTimer: null
    };
  },
  computed:{
    taskLabel(){ return window.TgcsUi.taskStateLabel(this.syncStatus); },
    isSinglePage(){ return this.configForm.app.page_layout !== "sidebar"; },
  },
  async mounted(){
    this.startSendCodeTimer();
    try {
      await this.bootstrap();
    } catch(error) {
      this.showAppError(window.TgcsApi.getErrorMessage(error, "页面初始化失败"));
    }
    this.setupSSE();
    this.loadVersionInfo();
  },
  beforeUnmount(){
    if(this.sendCodeTimer) clearInterval(this.sendCodeTimer);
    if(this.restartPolling) clearInterval(this.restartPolling);
    if(this.noticeTimer) clearTimeout(this.noticeTimer);
    if(this.connectionTimer) clearInterval(this.connectionTimer);
    if(this.sseConnection) this.sseConnection.close();
  },
  methods: window.TgcsAppMethods
});
if (window.TgcsI18n) window.TgcsI18n.install(app);
app.mount("#app");
