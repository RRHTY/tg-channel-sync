// 初始化向导与首页状态概览；仅展示状态并向上派发操作。
(() => {
  const { AppCard, SectionHeader, FormSection, FieldGroup, ActionBar, LanguageSelect } = window.TgcsUi;
  const HELP_LINK = "https://github.com/RRHTY/tg-channel-sync/issues/2";
const BotApiHint = {
  template: `<span>{{ $t('只有自建了机器人接口才需要填写。') }}<a :href="helpLink" target="_blank" class="text-blue-600 underline underline-offset-2">{{ $t('查看配置方法') }}</a></span>`,
  data(){ return { helpLink: HELP_LINK }; }
};

const SetupWizard = {
  props:["config","saving"], components:{ AppCard, SectionHeader, FormSection, FieldGroup, ActionBar, BotApiHint, LanguageSelect },
  template:`<app-card class="max-w-3xl mx-auto"><section-header title="首次设置" description="先填写机器人 Token，其他设置可以稍后再改。"></section-header><language-select class="mb-5"></language-select><form-section title="机器人" title-class="text-sm font-bold text-gray-800"><div class="form-stack"><field-group label="机器人 Token（必填）"><input v-model="config.telegram.bot_token" type="text" class="input-box"></field-group><field-group label="自建机器人接口地址（选填）"><input v-model="config.telegram.bot_api_base_url" type="text" class="input-box"><template #hint><bot-api-hint></bot-api-hint></template></field-group></div></form-section><form-section title="Telegram 账号" description="复制旧消息或保存到收藏夹时，需要在设置中登录账号。" title-class="text-sm font-bold text-gray-800"><div class="field-grid field-grid-md-2"><field-group label="账号 API ID"><input v-model="config.telegram.api_id" type="number" class="input-box"></field-group><field-group label="账号 API Hash"><input v-model="config.telegram.api_hash" type="text" class="input-box"></field-group></div></form-section><form-section title="网络代理" title-class="text-sm font-bold text-gray-800"><div class="form-stack"><label class="flex items-center text-sm"><input v-model="config.proxy.enabled" type="checkbox" class="mr-2">{{ $t('启用代理') }}</label><div class="field-grid field-grid-md-2" :class="{ 'settings-inactive': !config.proxy.enabled }"><field-group label="代理地址"><input v-model="config.proxy.host" type="text" class="input-box"></field-group><field-group label="代理端口"><input v-model="config.proxy.port" type="number" class="input-box"></field-group><field-group label="代理用户名（选填）"><input v-model="config.proxy.username" type="text" class="input-box"></field-group><field-group label="代理密码（选填）"><input v-model="config.proxy.password" type="password" class="input-box"></field-group></div></div></form-section><action-bar class-name="action-bar mt-6"><button @click="$emit('save', true)" :disabled="saving" class="btn-primary">{{ $t('保存并重启') }}</button><button @click="$emit('save', false)" :disabled="saving" class="btn-secondary">{{ $t('仅保存配置') }}</button></action-bar></app-card>`
};

const StatusOverview = {
  props:["appInfo","status"],
  computed:{ modeLabel(){ return {api:'API复制', clone:'下载重传', json:'导入聊天记录', public:'公开频道同步', dialog:'自动同步'}[String(this.status.mode || '').toLowerCase()] || ''; } },
  methods:{ taskStateLabel:window.TgcsUi.taskStateLabel, tone(v){ if(["已连接","已登录","运行中"].includes(v)) return "status-tone-positive"; if(["初始化中","连接超时","等待验证码","等待两步验证","需要登录"].includes(v)) return "status-tone-warning"; if(["启动失败","未配置"].includes(v)) return "status-tone-negative"; return "status-tone-info"; } },
  template:`<section class="status-grid" :aria-label="$t('连接与任务状态')">
    <div class="status-card" :class="tone(appInfo.bot.status)"><div class="status-label">{{ $t('机器人') }}</div><div class="status-value">{{ $t(appInfo.bot.status || '未配置') }}</div><div v-if="appInfo.bot.name" class="status-detail">{{ appInfo.bot.name }}</div></div>
    <div class="status-card" :class="tone(appInfo.user.status)"><div class="status-label">{{ $t('Telegram 账号') }}</div><div class="status-value">{{ $t(appInfo.user.status === '需要登录' ? '未登录' : (appInfo.user.status || '未配置')) }}</div><div v-if="appInfo.user.status === '需要登录'" class="status-detail"><button @click="$emit('open-settings')" class="font-semibold underline">{{ $t('前往设置登录') }}</button></div><div v-else-if="appInfo.user.name" class="status-detail">{{ appInfo.user.name }}</div></div>
    <div class="status-card" :class="tone(status.is_syncing ? '运行中' : '空闲')"><div class="status-label">{{ $t('任务状态') }}</div><button v-if="status.is_syncing || status.result" type="button" class="status-value status-task-link" @click="$emit('open-history')">{{ $t(status.is_syncing ? taskStateLabel(status) : status.result.label) }}</button><div v-else class="status-value">{{ $t('空闲') }}</div><div class="status-detail">{{ $t(modeLabel) }}</div></div>
    <div class="status-card status-tone-neutral"><div class="status-label">{{ $t('同步进度') }}</div><div class="status-value">{{ status.completed ?? status.current ?? 0 }}<template v-if="!status.is_syncing || !status.discovering"> / {{ status.total || 0 }}</template></div><div class="status-detail">{{ $t('已跳过 {count} 条', { count:status.skipped || 0 }) }}</div></div>
  </section>`
};

  Object.assign(window.TgcsComponents ||= {}, { BotApiHint, SetupWizard, StatusOverview });
})();
