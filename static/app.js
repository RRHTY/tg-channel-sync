const { createApp } = Vue;
const {
  AppCard,
  SectionHeader,
  FormSection,
  FieldGroup,
  FieldBadge,
  ActionBar,
  ToastBanner,
  LogPanel,
  SettingSectionNav,
  SettingGroup,
  ToggleField,
  MappingOptionBadges,
  EmptyState,
  SenderIdentityOptions,
  LanguageSelect,
  LanguageMenu,
} = window.TgcsUi;
const HELP_LINK = "https://github.com/RRHTY/tg-channel-sync/issues/2";

const BotApiHint = {
  template: `<p class="text-xs text-gray-500 mt-1">{{ $t('只有自建了机器人接口才需要填写。') }}<a :href="helpLink" target="_blank" class="text-blue-600 underline underline-offset-2">{{ $t('查看配置方法') }}</a></p>`,
  data(){ return { helpLink: HELP_LINK }; }
};

const SetupWizard = {
  props:["config","saving"], components:{ AppCard, SectionHeader, FormSection, FieldGroup, ActionBar, BotApiHint, LanguageSelect },
  template:`<app-card class="max-w-3xl mx-auto"><section-header title="首次设置" description="先填写机器人 Token，其他设置可以稍后再改。"></section-header><language-select class="mb-5"></language-select><form-section title="机器人" title-class="text-sm font-bold text-gray-800"><div class="form-stack"><field-group label="机器人 Token（必填）"><input v-model="config.telegram.bot_token" type="text" class="input-box"></field-group><field-group label="自建机器人接口地址（选填）"><input v-model="config.telegram.bot_api_base_url" type="text" class="input-box"><bot-api-hint></bot-api-hint></field-group></div></form-section><form-section title="Telegram 账号" description="复制旧消息或保存到收藏夹时，需要在设置中登录账号。" title-class="text-sm font-bold text-gray-800"><div class="field-grid field-grid-md-2"><field-group label="账号 API ID"><input v-model="config.telegram.api_id" type="number" class="input-box"></field-group><field-group label="账号 API Hash"><input v-model="config.telegram.api_hash" type="text" class="input-box"></field-group></div></form-section><form-section title="网络代理" title-class="text-sm font-bold text-gray-800"><div class="form-stack"><label class="flex items-center text-sm"><input v-model="config.proxy.enabled" type="checkbox" class="mr-2">{{ $t('启用代理') }}</label><div class="field-grid field-grid-md-2" :class="{ 'settings-inactive': !config.proxy.enabled }"><field-group label="代理地址"><input v-model="config.proxy.host" type="text" class="input-box"></field-group><field-group label="代理端口"><input v-model="config.proxy.port" type="number" class="input-box"></field-group><field-group label="代理用户名（选填）"><input v-model="config.proxy.username" type="text" class="input-box"></field-group><field-group label="代理密码（选填）"><input v-model="config.proxy.password" type="password" class="input-box"></field-group></div></div></form-section><action-bar class-name="action-bar mt-6"><button @click="$emit('save', true)" :disabled="saving" class="btn-primary">{{ $t('保存并重启') }}</button><button @click="$emit('save', false)" :disabled="saving" class="btn-secondary">{{ $t('仅保存配置') }}</button></action-bar></app-card>`
};

const StatusOverview = {
  props:["appInfo","status"],
  computed:{ modeLabel(){ return {api:'API复制', clone:'下载重传', json:'导入聊天记录', public:'公开频道同步'}[String(this.status.mode || '').toLowerCase()] || ''; } },
  methods:{ tone(v){ if(["已连接","已登录","运行中"].includes(v)) return "status-tone-positive"; if(["初始化中","连接超时","等待验证码","等待两步验证","需要登录"].includes(v)) return "status-tone-warning"; if(["启动失败","未配置"].includes(v)) return "status-tone-negative"; return "status-tone-info"; } },
  template:`<section class="status-grid" :aria-label="$t('连接与任务状态')">
    <div class="status-card" :class="tone(appInfo.bot.status)"><div class="status-label">{{ $t('机器人') }}</div><div class="status-value">{{ $t(appInfo.bot.status || '未配置') }}</div><div v-if="appInfo.bot.name" class="status-detail">{{ appInfo.bot.name }}</div></div>
    <div class="status-card" :class="tone(appInfo.user.status)"><div class="status-label">{{ $t('Telegram 账号') }}</div><div class="status-value">{{ $t(appInfo.user.status === '需要登录' ? '未登录' : (appInfo.user.status || '未配置')) }}</div><div v-if="appInfo.user.status === '需要登录'" class="status-detail"><button @click="$emit('open-settings')" class="font-semibold underline">{{ $t('前往设置登录') }}</button></div><div v-else-if="appInfo.user.name" class="status-detail">{{ appInfo.user.name }}</div></div>
    <div class="status-card" :class="tone(status.is_syncing ? '运行中' : '空闲')"><div class="status-label">{{ $t('任务状态') }}</div><button v-if="status.is_syncing || status.result" type="button" class="status-value status-task-link" @click="$emit('open-history')">{{ $t(status.is_syncing ? '运行中' : status.result.label) }}</button><div v-else class="status-value">{{ $t('空闲') }}</div><div class="status-detail">{{ $t(modeLabel) }}</div></div>
    <div class="status-card status-tone-neutral"><div class="status-label">{{ $t('同步进度') }}</div><div class="status-value">{{ status.current || 0 }} / {{ status.total || 0 }}</div><div class="status-detail">{{ $t('已跳过 {count} 条', { count:status.skipped || 0 }) }}</div></div>
  </section>`
};

const ChannelMapping = {
  props:["mappings", "saveMapping", "updateMapping"],
  components:{ AppCard, FieldGroup, MappingOptionBadges, EmptyState },
  data(){ return { source:"", target:"", realtime_sender:"bot", realtime_fallback_to_user:true, realtime_hash_perturb:false, to_saved:false, saving:false, adding:false, editing:null, editForm:{}, actionKey:"" }; },
  computed:{ mappingCount(){ return this.mappings?.mappings?.length || 0; } },
  methods:{
    toggleAdd(){
      if(this.saving) return;
      this.adding = !this.adding;
      if(this.adding) this.$nextTick(() => this.$el.querySelector('.mapping-form input')?.focus());
    },
    async saveRule(){
      if(this.saving) return;
      if(!this.source.trim() || (!this.to_saved && !this.target.trim())){
        this.$emit("log-error", "请填写来源频道和接收频道"); return;
      }
      this.saving = true;
      try {
        const saved = await this.saveMapping(this.source, this.target, {
          realtime_sender: this.to_saved ? "user" : this.realtime_sender,
          realtime_fallback_to_user: this.realtime_fallback_to_user ? "1" : "0",
          realtime_hash_perturb: this.realtime_hash_perturb ? "1" : "0",
          target_type: this.to_saved ? "saved" : "channel",
        });
        if(saved){ this.source = ""; this.target = ""; this.adding = false; }
      } finally { this.saving = false; }
    },
    edit(item){
      if(this.saving) return;
      this.editing = item;
      this.editForm = { source_title:item.source_title, target_title:item.target_title,
        realtime_sender:item.realtime_sender, realtime_fallback_to_user:item.realtime_fallback_to_user,
        realtime_hash_perturb:item.realtime_hash_perturb };
    },
    async saveEdit(){
      if(this.saving || !this.editing) return;
      const item = this.editing;
      this.saving = true;
      try { if(await this.updateMapping(item, { ...this.editForm }) && this.editing === item) this.editing = null; }
      finally { this.saving = false; }
    },
    async toggle(item){
      this.actionKey = item.source_id + ":" + item.target_id;
      try { await this.updateMapping(item, { enabled: !item.enabled }); }
      finally { this.actionKey = ""; }
    },
    remove(item){
      if(window.confirm(this.$t("删除这条自动同步？已经发出的消息和同步记录都会保留。"))) this.$emit("del", item.source_id, item.target_id);
    }
  },
  template:`
    <app-card class="mapping-workspace">
      <div class="panel-heading"><div><h2 class="panel-title">{{ $t('自动同步') }}</h2></div><div class="workspace-heading-actions"><span class="field-badge field-badge-muted">{{ $t('{count} 条', { count:mappingCount }) }}</span><button type="button" class="mapping-add-toggle" :class="adding ? 'btn-secondary' : 'btn-primary'" :disabled="saving" :aria-expanded="adding" aria-controls="mapping-add-form" @click="toggleAdd"><svg v-if="!adding" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke-linecap="round"/></svg>{{ $t(adding ? '取消添加' : '新增同步') }}</button></div></div>
      <fieldset v-show="adding" id="mapping-add-form" class="mapping-form" :disabled="saving" :aria-busy="saving">
        <div class="form-row">
          <field-group label="来源频道"><input v-model="source" :disabled="saving" :placeholder="$t('ID、@用户名或 t.me 链接')" class="input-box"></field-group>
          <field-group :label="to_saved ? '接收位置' : '接收频道'"><input v-if="!to_saved" v-model="target" :disabled="saving" :placeholder="$t('ID、@用户名或 t.me 链接')" class="input-box"><label class="identity-option destination-choice"><input type="checkbox" v-model="to_saved" :disabled="saving">{{ $t('保存到我的 Telegram 收藏夹') }}</label></field-group>
        </div>

        <div class="sync-options">
          <div class="form-stack">
            <field-group label="用谁发送"><select v-model="realtime_sender" :disabled="to_saved" class="input-box"><option value="bot">{{ $t('机器人') }}</option><option value="user">{{ $t('Telegram 账号') }}</option></select></field-group>
            <label class="identity-option"><input type="checkbox" v-model="realtime_fallback_to_user">{{ $t('机器人无法读取或发送时，改用 Telegram 账号') }}</label>
            <label class="identity-option"><input type="checkbox" v-model="realtime_hash_perturb">{{ $t('修改图片和视频的哈希（画面不变）') }}</label>
          </div>
        </div>
        <button @click="saveRule" :disabled="saving" class="btn-primary">{{ $t(saving ? '保存中…' : '添加同步') }}</button>
      </fieldset>
      <div class="mapping-scroll mt-4 space-y-2">
        <article v-for="item in mappings.mappings || []" :key="item.source_id + ':' + item.target_id" class="mapping-entry" :class="{ 'mapping-paused': !item.enabled }">
          <div class="mapping-route"><strong :title="item.source_id">{{ item.source_title || item.source_id }}</strong><span aria-hidden="true">→</span><strong :title="item.target_id">{{ item.target_title || item.target_id }}</strong></div>
          <div class="mapping-meta"><span>{{ $t(item.enabled ? '已启用' : '已暂停') }}</span><span>{{ $t(item.source_mode === 'public_user' ? 'Telegram 账号读取' : '机器人接收') }}</span></div>
          <div class="inline-actions">
            <button @click="$emit('use', item)">{{ $t('填入历史同步') }}</button><button :disabled="saving" @click="edit(item)">{{ $t('编辑') }}</button>
            <button :disabled="!!actionKey" @click="toggle(item)">{{ $t(item.enabled ? '暂停' : '恢复') }}</button><button @click="remove(item)" class="danger-text">{{ $t('删除') }}</button>
          </div>
          <fieldset v-if="editing && editing.source_id === item.source_id && editing.target_id === item.target_id" class="mapping-editor form-stack" :disabled="saving" :aria-busy="saving">
            <div class="form-row"><field-group label="来源备注"><input v-model="editForm.source_title" maxlength="100" class="input-box"></field-group><field-group label="接收方备注"><input v-model="editForm.target_title" maxlength="100" class="input-box"></field-group></div>
            <field-group label="用谁发送"><select v-model="editForm.realtime_sender" :disabled="item.source_mode === 'public_user' || item.target_type === 'saved'" class="input-box"><option value="bot">{{ $t('机器人') }}</option><option value="user">{{ $t('Telegram 账号') }}</option></select></field-group>
            <label class="identity-option"><input type="checkbox" v-model="editForm.realtime_fallback_to_user">{{ $t('机器人发送失败时，改用 Telegram 账号') }}</label>
            <label class="identity-option"><input type="checkbox" v-model="editForm.realtime_hash_perturb">{{ $t('修改图片和视频的哈希（画面不变）') }}</label>
            <div class="inline-actions"><button :disabled="saving" @click="saveEdit">{{ $t(saving ? '保存中…' : '保存修改') }}</button><button :disabled="saving" @click="editing=null">{{ $t('取消') }}</button></div>
          </fieldset>
        </article>
        <empty-state v-if="!mappingCount" text="选好两个频道，新增消息就会自动复制过去。"></empty-state>
      </div>
      <details class="compact-details mt-3"><summary>{{ $t('暂停期间的消息怎么办？') }}</summary><p class="field-hint">{{ $t('正在发送的消息不会撤回。用 Telegram 账号读取的公开频道会在恢复后补齐；由机器人接收的消息，需要手动运行历史同步来补齐。') }}</p></details>
    </app-card>
  `
};
const SyncPanel = {
  components:{ FieldGroup, SenderIdentityOptions },
  props:["status","form","stopping","starting","userAuth","hasLastParams","connected","presets"],
  data(){ return { hashPerturbByMode:{ clone:null, json:null }, presetName:'', selectedPreset:'' }; },
  computed:{
    modeLabel(){ return {api:'API复制', clone:'下载重传', json:'导入聊天记录', public:'公开频道同步'}[String(this.status.mode || '').toLowerCase()] || ''; },
    supportsSenderOptions(){ return (this.form.mode === "json" || this.form.mode === "clone") && this.form.target_type !== "saved"; },
    supportsHashPerturb(){ return this.form.mode === "json" || this.form.mode === "clone"; },
    modeHint(){ return { api:"通过 Telegram API 复制旧消息，无需下载文件。", clone:"下载文件后重新上传，可修改图片和视频的哈希（文件指纹）。", json:"导入 Telegram 电脑版导出的聊天记录。" }[this.form.mode]; },
    requiresAccount(){ return this.form.mode !== "json" || this.form.sender === "user" || this.form.target_type === "saved"; },
    accountInitializing(){ return this.requiresAccount && this.userAuth?.status === "initializing"; },
    needsLogin(){ return this.requiresAccount && !this.accountInitializing && this.userAuth?.status !== "authorized"; }
  },
  methods:{
    selectMode(mode){
      const currentMode = this.form.mode;
      if(currentMode === "clone" || currentMode === "json") this.hashPerturbByMode[currentMode] = this.form.hash_perturb;
      this.form.mode = mode;
      if(mode === "clone" || mode === "json"){
        this.form.hash_perturb = this.hashPerturbByMode[mode] ?? "1";
      }
    }
  },
  template:`<div class="card history-workspace" id="history-sync">
    <div class="panel-heading"><div><h2 class="panel-title">{{ $t('历史同步') }}</h2></div><div class="workspace-heading-actions"><span v-if="status.is_syncing" class="field-badge">{{ $t('运行中') }}</span><button type="button" class="text-action" @click="$emit('open-logs')">{{ $t('查看日志') }}</button></div></div>
    <div v-if="!status.is_syncing" class="restore-bar"><button type="button" :title="$t('记录只保存在这个浏览器中')" :disabled="starting || !hasLastParams" @click="$emit('restore')" class="text-action">{{ $t('沿用上次填写内容') }}</button><button type="button" :disabled="starting || !hasLastParams" @click="$emit('forget')" class="text-action">{{ $t('清除记录') }}</button></div>
    <details class="compact-details preset-panel"><summary>{{ $t('任务预设') }}</summary>
      <fieldset class="form-surface" :disabled="status.is_syncing || starting">
        <p class="field-hint">{{ $t('保存常用任务参数；同名保存会更新预设。预设只保存在当前浏览器，填入后手动开始。') }}</p>
        <div class="preset-row"><field-group label="预设名称"><input v-model.trim="presetName" maxlength="60" class="input-box"></field-group><button type="button" class="btn-secondary" :disabled="!presetName" @click="$emit('save-preset', presetName)">{{ $t('保存当前参数') }}</button></div>
        <div class="preset-row"><field-group label="已保存预设"><select v-model="selectedPreset" @change="presetName = selectedPreset" class="input-box"><option value="">{{ $t('选择预设') }}</option><option v-for="preset in presets" :key="preset.name" :value="preset.name">{{ preset.name }}</option></select></field-group><button type="button" class="btn-secondary" :disabled="!selectedPreset || !(presets || []).some(p => p.name === selectedPreset)" @click="$emit('load-preset', selectedPreset)">{{ $t('填入预设') }}</button><button type="button" class="delete-action" :disabled="!selectedPreset || !(presets || []).some(p => p.name === selectedPreset)" @click="$emit('delete-preset', selectedPreset); selectedPreset = ''; presetName = ''">{{ $t('删除预设') }}</button></div>
      </fieldset>
    </details>
    <fieldset class="form-surface" :disabled="status.is_syncing || starting" :class="{ 'opacity-50': status.is_syncing || starting }">
      <div class="mode-switch" :aria-label="$t('同步模式')"><button type="button" @click="selectMode('json')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'json' }">{{ $t('JSON 导入') }}</button><button type="button" @click="selectMode('api')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'api' }">{{ $t('API复制') }}</button><button type="button" @click="selectMode('clone')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'clone' }">{{ $t('下载重传') }}</button></div>
      <p class="field-hint">{{ $t(modeHint) }}</p>
      <p v-if="accountInitializing" class="text-sm text-gray-500" role="status">{{ $t('正在连接 Telegram 账号，请稍候…') }}</p>
      <p v-else-if="needsLogin" class="inline-warning">{{ $t('请先登录 Telegram 账号才能使用此功能。') }}<button type="button" class="text-action" @click="$emit('open-settings')">{{ $t('前往设置登录') }}</button></p>
      <div class="sync-basics"><div v-if="form.mode !== 'json'" class="form-row"><field-group label="来源频道"><input v-model="form.source_id" :placeholder="$t('ID 或 t.me 链接')" class="input-box"></field-group><field-group :label="form.target_type === 'saved' ? '接收位置' : '接收频道'"><input v-if="form.target_type !== 'saved'" v-model="form.target_id" :placeholder="$t('ID 或 t.me 链接')" class="input-box"><label class="choice-card destination-choice"><input type="checkbox" v-model="form.target_type" true-value="saved" false-value="channel"><span class="choice-title">{{ $t('保存到我的 Telegram 收藏夹') }}</span></label></field-group></div>
      <div v-else class="form-surface"><field-group :label="form.target_type === 'saved' ? '接收位置' : '接收频道'"><input v-if="form.target_type !== 'saved'" v-model="form.target_id" :placeholder="$t('ID 或 t.me 链接')" class="input-box"><label class="choice-card destination-choice"><input type="checkbox" v-model="form.target_type" true-value="saved" false-value="channel"><span class="choice-title">{{ $t('保存到我的 Telegram 收藏夹') }}</span></label></field-group><field-group label="JSON 文件路径"><input v-model="form.json_path" :placeholder="$t('例如 D:/Export/result.json')" class="input-box font-mono text-sm"></field-group><p class="field-hint">{{ $t('填写运行本程序的电脑上的文件路径，图片和视频不要移出导出文件夹。Docker 用户请填写容器内路径。') }}</p></div>

      </div><div v-if="form.mode === 'api' || form.mode === 'clone'" class="form-row sync-range"><field-group label="起始消息 ID"><input v-model="form.start_id" type="number" min="0" :placeholder="$t('留空：从头开始')" class="input-box"></field-group><field-group label="结束消息 ID"><input v-model="form.end_id" type="number" min="0" :placeholder="$t('留空：直到最新')" class="input-box"></field-group></div>
      <div class="sync-options"><div class="form-surface">
        <sender-identity-options v-if="supportsSenderOptions" :sender="form.sender" :fallback-value="form.clone_fallback_to_user" :show-hash-option="supportsHashPerturb" :hash-value="form.hash_perturb" fallback-true-value="1" fallback-false-value="0" hash-true-value="1" hash-false-value="0" @update:sender="form.sender = $event" @update:fallback="form.clone_fallback_to_user = $event" @update:hash="form.hash_perturb = $event"></sender-identity-options>
        <div v-if="form.mode === 'json'" class="form-row"><field-group label="来源频道用户名（可选）"><input v-model="form.json_source_username" :placeholder="$t('@username，用于链接改写')" class="input-box"></field-group><field-group label="相隔多少秒以内的消息合成相册"><input v-model="form.json_media_group_window_seconds" type="number" min="1" step="1" class="input-box"></field-group></div>
        <field-group label="每条消息间隔（秒）"><input v-model="form.delay" type="number" step="0.5" min="0.5" class="input-box"></field-group>
        <label class="choice-card"><input type="checkbox" v-model="form.force_send" true-value="1" false-value="0"><span><span class="choice-title">{{ $t('重新发送已同步的消息') }}</span><span class="choice-description">{{ $t('会产生重复消息') }}</span></span></label>
      </div></div>
    </fieldset>
<div class="sync-action-row">    <div v-if="status.is_syncing || status.result" class="progress-shell"><template v-if="status.is_syncing"><div class="sync-progress-meta mb-2 flex justify-between text-xs font-semibold"><span>{{ $t(modeLabel) }}</span><span>{{ status.current }} / {{ status.total }}</span></div><div class="sync-progress-track mb-3"><div class="sync-progress-value" :style="{ width: (status.total > 0 ? status.current / status.total * 100 : 0) + '%' }"></div></div><p class="break-all text-xs text-slate-500">{{ status.current_text ? status.current_text : $t('已跳过 {count} 条', { count:status.skipped || 0 }) }}</p></template><div v-else-if="status.result" role="status" class="text-sm"><p>{{ $t('{result} · 成功 {sent} · 跳过 {skipped} · 失败 {failed}', { result:$t(status.result.label), sent:status.result.sent, skipped:status.result.skipped, failed:status.result.failed }) }}</p><p v-if="status.result.unmapped" class="text-amber-700">{{ $t('{count} 条无法确认是否发送成功；再次运行可能重复发送。', { count:status.result.unmapped }) }}</p><p v-if="status.result.failed_batches" class="text-amber-700">{{ $t('{count} 批消息读取失败，详见日志。', { count:status.result.failed_batches }) }}</p><p v-if="status.result.error" class="break-all text-red-600">{{ $tm(status.result.error) }}</p></div><div v-else class="flex min-h-[56px] items-center text-xs text-slate-400">{{ $t('等待任务') }}</div></div>
<div class="sync-submit">    <button v-if="!status.is_syncing" type="button" :disabled="starting || !connected" @click="$emit('start', form)" class="btn-primary">{{ $t(starting ? '启动中…' : (!connected ? '等待连接恢复' : '开始同步')) }}</button><button v-else-if="stopping" type="button" class="btn-primary !bg-red-600">{{ $t('正在停止') }}<span class="dot-anim"></span></button><button v-else type="button" :disabled="!connected" @click="$emit('stop')" class="btn-primary !bg-red-600">{{ $t('停止同步') }}</button>
</div></div>  </div>`
};

const LogViewer = {
  components:{ LogPanel },
  props:["sysLogs","msgLogs"],
  data(){ return { activeKind:"system", openedKinds:{ system:true, message:false } }; },
  methods:{
    selectKind(kind){
      this.activeKind = kind;
      if(this.openedKinds[kind]) return;
      this.openedKinds[kind] = true;
      this.$nextTick(() => {
        const panel = document.getElementById(kind === "system" ? "sys-log-panel" : "msg-log-panel");
        if(panel?.getClientRects().length) panel.scrollTop = panel.scrollHeight;
      });
    }
  },
  template:`<div class="log-workspace" :aria-description="$t('导出可获取当前保留的全部日志')">
    <div class="log-switch" role="group" :aria-label="$t('日志类型')"><button type="button" :aria-pressed="activeKind === 'system'" aria-controls="sys-log-card" :class="{ active: activeKind === 'system' }" @click="selectKind('system')">{{ $t('系统日志 · {count}', { count:(sysLogs || []).length }) }}</button><button type="button" :aria-pressed="activeKind === 'message'" aria-controls="msg-log-card" :class="{ active: activeKind === 'message' }" @click="selectKind('message')">{{ $t('消息日志 · {count}', { count:(msgLogs || []).length }) }}</button></div>
    <log-panel v-show="activeKind === 'system'" id="sys-log-card" title="系统日志" description="最近记录" :logs="sysLogs" kind="system" panel-id="sys-log-panel" @clear="$emit('clear-sys-logs')" @export="$emit('export-sys-logs')"></log-panel>
    <log-panel v-show="activeKind === 'message'" id="msg-log-card" title="消息日志" description="最近记录" :logs="msgLogs" kind="message" panel-id="msg-log-panel" @clear="$emit('clear-msg-logs')" @export="$emit('export-msg-logs')"></log-panel>
  </div>`
};

const GlobalFilters = {
  props:["settings","rules","newRule","saving","updateRule","moveRule"],
  components:{ FieldGroup },
  data(){ return { editingId:null, previewText:"", previewFile:"", previewResult:null, previewBusy:false, previewVersion:0, typeLabels:{ sync_text:"文本", sync_photo:"图片", sync_video:"视频", sync_document:"文件", sync_audio:"音频", sync_voice:"语音", sync_sticker:"贴纸", sync_gif:"动图" } }; },
  computed:{ ruleCount(){ return (this.rules || []).length; } },
  watch:{
    newRule:{ deep:true, handler(){ this.invalidatePreview(); } },
    rules:{ deep:true, handler(){ this.invalidatePreview(); if(this.editingId && !this.rules.some(rule => rule.id === this.editingId)) this.cancelEdit(); } },
    previewText(){ this.invalidatePreview(); },
    previewFile(){ this.invalidatePreview(); }
  },
  methods:{
    edit(rule){
      if(this.saving) return;
      this.editingId = rule.id;
      Object.assign(this.newRule, {rule_type:['drop','skip_media'].includes(rule.rule_type) ? 'drop' : 'replace', pattern:rule.pattern, replacement:rule.replacement || '', is_case_sensitive:rule.is_case_sensitive});
      this.$nextTick?.(() => this.$el.querySelector('.filter-form input')?.focus());
    },
    cancelEdit(){
      this.editingId = null;
      Object.assign(this.newRule, {pattern:'', replacement:''});
    },
    async saveRule(){
      if(this.saving) return;
      if(this.editingId){
        if(await this.updateRule(this.editingId, {...this.newRule})) this.cancelEdit();
      } else this.$emit('add-rule', this.newRule);
    },
    async previewChain(){
      const version = this.previewVersion;
      this.previewBusy = true;
      try {
        const api = window.TgcsApi;
        const result = api.ensureSuccess(await api.postJson('/api/filter_rules/preview_chain', {text:this.previewText, file_name:this.previewFile}), '预览失败');
        if(version === this.previewVersion) this.previewResult = result;
      } catch(error) {
        if(version === this.previewVersion) this.previewResult = {error:window.TgcsApi.getErrorMessage(error, '预览失败')};
      } finally { this.previewBusy = false; }
    },
    invalidatePreview(){ this.previewVersion++; this.previewResult = null; },
    async preview(){
      const version = this.previewVersion;
      this.previewBusy = true;
      try {
        const api = window.TgcsApi;
        const result = api.ensureSuccess(await api.postJson("/api/filter_rules/preview", { ...this.newRule, text:this.previewText, file_name:this.previewFile }), "预览失败");
        if (version === this.previewVersion) this.previewResult = result;
      } catch(error) {
        if (version === this.previewVersion) this.previewResult = {error:window.TgcsApi.getErrorMessage(error, "预览失败")};
      } finally { this.previewBusy = false; }
    }
  },
  template:`<div class="filters-workspace">
    <div class="card">
      <div class="panel-heading"><div><h2 class="panel-title">{{ $t('要同步哪些内容') }}</h2></div></div>
      <div class="grid grid-cols-2 gap-2 sm:grid-cols-4 mb-4"><label v-for="(label, key) in typeLabels" :key="key" class="choice-card !p-2"><input type="checkbox" v-model="settings[key]" true-value="1" false-value="0"><span class="choice-title">{{ $t(label) }}</span></label></div>
      <button @click="$emit('save-settings', settings)" class="btn-secondary">{{ $t('保存选择') }}</button>
    </div>
    <div class="card">
      <div class="panel-heading"><div><h2 class="panel-title">{{ $t('内容过滤（正则）') }}</h2></div><span class="field-badge field-badge-muted">{{ $t('{count} 条', { count:ruleCount }) }}</span></div>
      <p class="field-hint mb-3">{{ $t('规则按列表顺序执行；相册中有一条被屏蔽，整组都会跳过。') }}</p>
      <fieldset class="filter-form mb-4" :disabled="saving" :aria-busy="saving">
        <field-group label="规则类型"><select v-model="newRule.rule_type" class="input-box"><option value="replace">{{ $t('替换文本') }}</option><option value="drop">{{ $t('屏蔽消息') }}</option></select></field-group>
        <field-group label="正则表达式"><input v-model="newRule.pattern" maxlength="1000" type="text" :placeholder="$t('例如：广告|推广')" class="input-box font-mono"></field-group>
        <field-group v-if="newRule.rule_type === 'replace'" label="替换内容" hint="留空则删除匹配到的文字"><input v-model="newRule.replacement" maxlength="1000" type="text" class="input-box"></field-group>
        <label class="identity-option text-xs text-slate-600"><input type="checkbox" v-model="newRule.is_case_sensitive" :true-value="1" :false-value="0">{{ $t('区分大小写') }}</label>
        <div class="rule-form-actions"><button @click="saveRule" :disabled="saving || !newRule.pattern" class="btn-primary">{{ $t(saving ? '保存中…' : (editingId ? '保存规则' : '添加规则')) }}</button><button v-if="editingId" type="button" class="btn-secondary" @click="cancelEdit">{{ $t('取消编辑') }}</button></div>
      </fieldset>
      <details class="compact-details mb-4"><summary>{{ $t('试一下这条规则') }}</summary><div class="form-surface">
        <p class="field-hint">{{ $t('只测试上方这条规则，不会保存或发送消息。带格式的文字按 HTML 匹配。') }}</p>
        <textarea v-model="previewText" maxlength="4000" rows="3" :aria-label="$t('预览文本')" :placeholder="$t('粘贴一段示例文本…')" class="input-box"></textarea>
        <input v-model="previewFile" maxlength="255" :aria-label="$t('预览文件名')" :placeholder="$t('文件名（可选，例如 video.mp4）')" class="input-box">
        <button type="button" @click="preview" :disabled="previewBusy || !newRule.pattern" class="btn-secondary">{{ $t(previewBusy ? '预览中…' : '查看结果') }}</button>
        <button type="button" @click="previewChain" :disabled="previewBusy || saving" class="btn-secondary">{{ $t('测试全部已保存规则') }}</button>
        <p class="field-hint">{{ $t('全部规则按列表顺序执行，忽略已停用规则和未保存的修改。') }}</p>
        <div v-if="previewResult" class="preview-result" role="status">
          <p v-if="previewResult.error" class="text-red-600">{{ $tm(previewResult.error) }}</p>
          <template v-else>
            <p v-if="previewResult.matched_rule_ids">{{ $t('命中规则：{ids}', {ids:previewResult.matched_rule_ids.join(', ') || '—'}) }}</p>
            <p v-if="previewResult.dropped_rule_id">{{ $t('被规则 #{id} 屏蔽', {id:previewResult.dropped_rule_id}) }}</p>
            <p>{{ $t(previewResult.dropped ? '这条消息会被跳过；同一相册也会一起跳过' : (previewResult.matched ? '替换后的内容' : '没有匹配到，内容不变')) }}</p>
            <pre v-if="!previewResult.dropped || previewResult.matched_rule_ids">{{ previewResult.text || $t('（空文本）') }}</pre>
          </template>
        </div>
      </div></details>
<ul class="rule-scroll"><li v-for="(rule, index) in rules" :key="rule.id" class="mapping-item rule-item" :class="{'rule-disabled':!rule.enabled}">
  <div class="rule-copy"><span class="rule-kind">#{{ rule.id }} · {{ $t(['drop','skip_media'].includes(rule.rule_type) ? '屏蔽消息' : '替换文本') }} · {{ $t(rule.enabled ? '已启用' : '已停用') }}</span><div class="rule-expression"><span>{{ rule.pattern }}</span><template v-if="['replace','replace_text'].includes(rule.rule_type)"><span class="rule-arrow" aria-hidden="true">→</span><span class="rule-replacement">{{ rule.replacement || $t('(删除)') }}</span></template></div></div>
  <div class="rule-actions"><button type="button" class="btn-secondary" :disabled="saving" @click="edit(rule)">{{ $t('编辑') }}</button><button type="button" class="btn-secondary" :disabled="saving" :aria-pressed="rule.enabled" @click="updateRule(rule.id, {enabled:!rule.enabled})">{{ $t(rule.enabled ? '停用' : '启用') }}</button><button type="button" class="btn-secondary" :disabled="saving || index === 0" @click="moveRule(rule.id, 'up')">{{ $t('上移') }}</button><button type="button" class="btn-secondary" :disabled="saving || index === rules.length - 1" @click="moveRule(rule.id, 'down')">{{ $t('下移') }}</button><button type="button" :disabled="saving" @click="$emit('del-rule', rule.id)" class="delete-action">{{ $t('删除') }}</button></div>
</li><li v-if="!(rules || []).length" class="empty-state">{{ $t('暂无规则') }}</li></ul>
    </div>
  </div>`
};
const UserAuthPanel = {
  props:["auth","submitting","cooldown"],
  components:{ AppCard, SectionHeader, ActionBar, FieldBadge },
  data(){ return { phoneNumber:"", phoneCode:"", password:"" }; },
  watch:{ auth:{ immediate:true, handler(v){ if(v && v.phone_number) this.phoneNumber = v.phone_number; } } },
  template:`
    <app-card id="settings-account" class="settings-section-card">
      <div class="settings-section-header">
        <div class="settings-section-title-row">
          <h2 class="settings-section-title">{{ $t('Telegram 账号') }}</h2>

        </div>
      </div>

      <div class="settings-auth-shell">
        <div class="settings-auth-status">
          <div class="settings-auth-status-head">
            <div>
              <div class="settings-auth-status-title">{{ $t('当前状态') }}</div>
              <div class="settings-auth-status-text mt-1">{{ $t(auth.status_label || '未登录') }}</div>
            </div>

          </div>
          <div class="settings-auth-meta">
            <div class="text-xs text-slate-500" v-if="auth.phone_number">{{ $t('手机号：{phone}', { phone:auth.phone_number }) }}</div>
            <div class="text-xs text-amber-700" v-if="auth.password_hint">{{ $t('密码提示：{hint}', { hint:auth.password_hint }) }}</div>

          </div>
          <div v-if="auth.status === 'authorized'" class="pt-1">
            <button @click="$emit('switch-account')" :disabled="submitting" class="btn-secondary md:w-auto">{{ $t('切换账号') }}</button>
          </div>
        </div>

        <div v-if="auth.status !== 'authorized'" class="settings-auth-step">
          <div class="settings-auth-step-title">
            {{ $t(auth.awaiting_password ? '输入两步验证密码' : (auth.awaiting_code ? '输入验证码' : '输入手机号')) }}
          </div>
          <p class="settings-auth-step-description">
            {{ $t(auth.awaiting_password
              ? '如果账号开启了两步验证，请输入密码登录。'
              : (auth.awaiting_code
                ? '请填写 Telegram 发来的验证码。'
                : '请使用你的 Telegram 手机号，包含国家或地区代码。')) }}
          </p>

          <div class="form-stack mt-4">
            <div v-if="!auth.awaiting_code && !auth.awaiting_password" class="flex flex-col gap-3 md:flex-row">
              <input v-model="phoneNumber" type="text" :aria-label="$t('手机号')" :placeholder="$t('手机号，例如 +8613712345678')" class="input-box">
              <button @click="$emit('send-code', phoneNumber)" :disabled="submitting || cooldown > 0" class="btn-primary md:w-auto md:min-w-[160px]">
                {{ cooldown > 0 ? $t('{seconds}s 后重试', { seconds:cooldown }) : $t('发送验证码') }}
              </button>
            </div>

            <div v-if="auth.awaiting_code" class="form-stack">
              <input v-model="phoneCode" type="text" :aria-label="$t('输入验证码')" :placeholder="$t('输入验证码')" class="input-box">
              <action-bar>
                <button @click="$emit('verify-code', phoneCode)" :disabled="submitting" class="btn-primary">{{ $t('登录') }}</button>
                <button @click="$emit('cancel-auth')" :disabled="submitting" class="btn-secondary">{{ $t('取消') }}</button>
              </action-bar>
            </div>

            <div v-if="auth.awaiting_password" class="form-stack">
              <input v-model="password" type="password" :aria-label="$t('输入两步验证密码')" :placeholder="$t('输入两步验证密码')" class="input-box">
              <action-bar>
                <button @click="$emit('submit-password', password)" :disabled="submitting" class="btn-primary">{{ $t('登录') }}</button>
                <button @click="$emit('cancel-auth')" :disabled="submitting" class="btn-secondary">{{ $t('取消') }}</button>
              </action-bar>
            </div>
          </div>
        </div>
      </div>
    </app-card>
  `
};

const SettingsPanel = {
  props:["config","saving","userAuth","authSubmitting","sendCodeCooldown"],
  data(){ return { themes:[
    { id:"clover", name:"CLover", mark:"✦", colors:["#aabb22", "#fff8b2", "#52c4ee"] },
    { id:"sakura", name:"Sakura Pop", mark:"❀", colors:["#f27aa6", "#fff0b8", "#79cef2"] },
    { id:"mint", name:"Mint Melody", mark:"♫", colors:["#51cbb0", "#ffd1e7", "#6bc8ff"] },
    { id:"starlight", name:"Starlight", mark:"★", colors:["#8b7cf6", "#ffe9a8", "#61dbe9"] },
  ] }; },
  methods:{
    chooseTheme(theme){
      this.config.app.theme = theme;
      this.$emit("preview-theme", theme);
    },
    onThemeKeydown(event, index){
      const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
      if(!keys.includes(event.key)) return;
      event.preventDefault();
      let nextIndex = index;
      if(event.key === "Home") nextIndex = 0;
      else if(event.key === "End") nextIndex = this.themes.length - 1;
      else if(event.key === "ArrowRight" || event.key === "ArrowDown") nextIndex = (index + 1) % this.themes.length;
      else nextIndex = (index - 1 + this.themes.length) % this.themes.length;
      const nextTheme = this.themes[nextIndex].id;
      this.chooseTheme(nextTheme);
      this.$nextTick(() => document.querySelector(`[data-theme-option="${nextTheme}"]`)?.focus());
    },
  },
  // Legacy layout signature kept for UI regression tests:
  // components:{ AppCard, SectionHeader, FormSection, FieldGroup, ActionBar, BotApiHint, UserAuthPanel }
  components:{ AppCard, SectionHeader, FormSection, FieldGroup, ActionBar, BotApiHint, UserAuthPanel, SettingSectionNav, SettingGroup, ToggleField, FieldBadge, LanguageSelect },
  template:`
    <div class="settings-shell">
      <app-card id="settings-appearance" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('界面主题') }}</h2>

          </div>
        </div>
        <language-select class="mb-5 max-w-xl"></language-select>
        <div class="theme-picker" role="radiogroup" :aria-label="$t('界面主题')">
          <button
            v-for="(theme, index) in themes"
            :key="theme.id"
            type="button"
            role="radio"
            :aria-checked="config.app.theme === theme.id"
            :tabindex="config.app.theme === theme.id ? 0 : -1"
            :data-theme-option="theme.id"
            class="theme-option"
            :class="{ 'theme-option-active': config.app.theme === theme.id }"
            :style="{ '--swatch-primary': theme.colors[0], '--swatch-warm': theme.colors[1], '--swatch-info': theme.colors[2] }"
            @click="chooseTheme(theme.id)"
            @keydown="onThemeKeydown($event, index)"
          >
            <span class="theme-mark" aria-hidden="true">{{ theme.mark }}</span>
            <span class="theme-option-name">{{ theme.name }}</span>
            <span class="theme-swatches" aria-hidden="true"><i></i><i></i><i></i></span>
          </button>
        </div>
        <div class="mt-5 max-w-xl">
          <field-group label="页面布局" hint="单页展示全部功能，宽屏自动排成两列；侧边栏按菜单切换。选择后即时生效，保存配置后保留。">
            <select v-model="config.app.page_layout" class="input-box">
              <option value="single">{{ $t('单页（默认）') }}</option>
              <option value="sidebar">{{ $t('侧边栏') }}</option>
            </select>
          </field-group>
        </div>
      </app-card>

      <app-card id="settings-basic" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('连接设置') }}</h2>

          </div>
        </div>

        <div class="settings-grid settings-grid-12">
          <setting-group
            class="span-8 span-12"
            title="机器人与账号"
          >
            <div class="settings-grid settings-grid-12">
              <field-group class="span-12" label="机器人 Token">
                <input v-model="config.telegram.bot_token" type="text" class="input-box">
              </field-group>
              <field-group class="span-12" label="自建机器人接口地址（选填）">
                <input v-model="config.telegram.bot_api_base_url" type="text" class="input-box">
                <bot-api-hint></bot-api-hint>
              </field-group>
              <field-group class="span-6" label="账号 API ID">
                <input v-model="config.telegram.api_id" type="number" class="input-box">
              </field-group>
              <field-group class="span-6" label="账号 API Hash">
                <input v-model="config.telegram.api_hash" type="text" class="input-box">
              </field-group>
            </div>
          </setting-group>

          <setting-group
            class="span-4 span-12"
            title="程序设置"
          >
            <div class="settings-grid-tight">
              <field-group label="网页端口">
                <input v-model="config.server.port" type="number" class="input-box">
              </field-group>
              <field-group label="每条消息间隔（秒）">
                <input v-model="config.sync.default_delay" type="number" step="0.5" min="0.5" class="input-box">
              </field-group>
              <toggle-field
                label="启动后自动打开浏览器"

                :checked="config.server.auto_open_browser"
                @update:checked="config.server.auto_open_browser = $event"
              ></toggle-field>
            </div>
          </setting-group>

          <setting-group
            class="span-12"
            title="网络代理"
          >
            <div class="settings-grid-tight">
              <toggle-field
                label="启用代理"

                :checked="config.proxy.enabled"
                @update:checked="config.proxy.enabled = $event"
              ></toggle-field>
              <div class="settings-grid settings-grid-md-2" :class="{ 'settings-inactive': !config.proxy.enabled }">
                <field-group label="代理地址">
                  <input v-model="config.proxy.host" type="text" class="input-box">
                </field-group>
                <field-group label="代理端口">
                  <input v-model="config.proxy.port" type="number" class="input-box">
                </field-group>
                <field-group label="代理用户名（选填）">
                  <input v-model="config.proxy.username" type="text" class="input-box">
                </field-group>
                <field-group label="代理密码（选填）">
                  <input v-model="config.proxy.password" type="password" class="input-box">
                </field-group>
              </div>
            </div>
          </setting-group>
        </div>
      </app-card>

      <app-card id="settings-sync" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('同步设置') }}</h2>

          </div>
        </div>

        <div class="settings-grid settings-grid-md-2">
          <setting-group
            title="默认行为"
          >
            <div class="toggle-grid">
              <toggle-field
                label="默认重新发送已同步的消息" description="开启后会产生重复消息"
                :checked="config.sync.force_send"
                @update:checked="config.sync.force_send = $event"
              ></toggle-field>
              <toggle-field
                label="在转发或回复的内容前标明原始来源"
                :checked="config.sync.add_external_source_header"
                @update:checked="config.sync.add_external_source_header = $event"
              ></toggle-field>
            </div>
          </setting-group>

          <setting-group
            title="文件上传"
          >
            <div class="toggle-grid">
              <field-group label="机器人单个文件上传上限（MB）">
                <input v-model="config.sync.bot_upload_max_mb" type="number" step="1" min="1" class="input-box">
              </field-group>
            </div>
          </setting-group>
        </div>

        <setting-group
          class="mt-4"
          title="多个机器人轮流上传"
        >
          <div class="settings-grid-tight">
            <field-group label="其他机器人 Token" hint="每行填写一个 Token。">
              <textarea v-model="config.telegram.extra_bot_tokens" rows="4" class="input-box font-mono text-sm"></textarea>
            </field-group>
            <toggle-field
              label="达到上传量上限后换一个机器人"
              :checked="config.sync.bot_rate_limit_enabled"
              @update:checked="config.sync.bot_rate_limit_enabled = $event"
            ></toggle-field>
            <div class="settings-grid settings-grid-md-3" :class="{ 'settings-inactive': !config.sync.bot_rate_limit_enabled }">
              <field-group label="上传量上限（GB）">
                <input v-model="config.sync.bot_rate_limit_gb" type="number" step="0.1" min="0.1" class="input-box">
              </field-group>
              <field-group label="计算最近多少小时的上传量">
                <input v-model="config.sync.bot_rate_limit_window_hours" type="number" step="1" min="1" class="input-box">
              </field-group>
              <field-group label="每次暂停上传多久（分钟）">
                <input v-model="config.sync.bot_rate_limit_cooldown_minutes" type="number" step="1" min="1" class="input-box">
              </field-group>
            </div>
          </div>
        </setting-group>
      </app-card>

      <app-card id="settings-logs" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('日志设置') }}</h2>

          </div>
        </div>

        <div class="settings-grid settings-grid-md-2">
          <field-group label="系统日志保留条数">
            <input v-model="config.sync.system_log_retention_limit" type="number" step="1" min="100" class="input-box">
          </field-group>
          <field-group label="消息日志保留条数">
            <input v-model="config.sync.message_log_retention_limit" type="number" step="1" min="100" class="input-box">
          </field-group>
        </div>
        <div class="mt-4">
          <toggle-field
            label="在终端显示调试日志"
            :checked="config.app.debug_terminal_logs"
            @update:checked="config.app.debug_terminal_logs = $event"
          ></toggle-field>
        </div>
      </app-card>

      <user-auth-panel
        :auth="userAuth"
        :submitting="authSubmitting"
        :cooldown="sendCodeCooldown"
        @send-code="$emit('send-code', $event)"
        @verify-code="$emit('verify-code', $event)"
        @submit-password="$emit('submit-password', $event)"
        @cancel-auth="$emit('cancel-auth')"
        @switch-account="$emit('switch-account')"
      ></user-auth-panel>

      <app-card id="settings-actions" class="settings-section-card settings-action-card">
        <div class="settings-section-header !mb-0 !border-b-0 !pb-0">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('操作') }}</h2>
            <span class="settings-compact-note">{{ $t('修改机器人、账号或网络设置后，需要重启程序。') }}</span>
          </div>
        </div>
        <action-bar class-name="action-bar mt-4">
          <button @click="$emit('save-config', false)" :disabled="saving" class="btn-primary md:w-auto md:min-w-[160px]">{{ $t('保存设置') }}</button>
          <button @click="$emit('save-restart')" :disabled="saving" class="btn-secondary md:w-auto md:min-w-[160px]">{{ $t('保存并重启') }}</button>
        </action-bar>
      </app-card>
    </div>
  `
};

const app = createApp({
  components:{ SetupWizard, StatusOverview, ChannelMapping, SyncPanel, LogViewer, SettingsPanel, GlobalFilters, ToastBanner, LanguageMenu },
  data(){ return { syncStarting:false, bootstrapReady:false, connectionState:"connecting", lastStatusAt:0, connectionTimer:null, lastSyncParams:null, syncPresets:[], currentView:"home", workspaceSection:["history","automatic","filters","logs"].includes(window.location?.hash?.slice(1)) ? window.location.hash.slice(1) : "history", workspaceLogsOpened:false, appInfo:{ bot:{}, user:{} }, mappings:{ mappings:[], grouped_mappings:[] }, filterRules:[], filterSaving:false, newFilter:{ rule_type:"replace", pattern:"", replacement:"", is_case_sensitive:0 }, settings:{ sync_text:"1", sync_photo:"1", sync_video:"1", sync_document:"1", sync_audio:"1", sync_voice:"1", sync_sticker:"1", sync_gif:"1" }, configForm:{ telegram:{ bot_token:"", extra_bot_tokens:"", api_id:"", api_hash:"", bot_api_base_url:"" }, proxy:{ enabled:false, host:"127.0.0.1", port:7897, username:"", password:"" }, server:{ host:"127.0.0.1", port:8011, auto_open_browser:true }, sync:{ default_delay:5, force_send:false, add_external_source_header:false, system_log_retention_limit:1000, message_log_retention_limit:5000, bot_upload_max_mb:50, bot_rate_limit_enabled:false, bot_rate_limit_gb:10, bot_rate_limit_window_hours:24, bot_rate_limit_cooldown_minutes:300, realtime_sender:"bot", realtime_fallback_to_user:true, realtime_hash_perturb:false }, app:{ portable_mode:true, log_level:"INFO", debug_terminal_logs:false, theme:"clover", page_layout:"single" } }, setupStatus:{ needs_setup:false }, syncForm:{ mode:"api", sender:"bot", source_id:"", target_id:"", start_id:"", end_id:"", json_path:"", json_source_username:"", json_media_group_window_seconds:3, delay:5, force_send:"0", hash_perturb:"0", clone_fallback_to_user:"1", target_type:"channel" }, syncStatus:{ is_syncing:false, mode:"", total:0, current:0, skipped:0 }, userAuthRevision:0, userAuth:{ status:"initializing", status_label:"正在连接", awaiting_code:false, awaiting_password:false, phone_number:"", password_hint:"", send_code_cooldown:0 }, versionInfo:{ status:"idle", current_version:"", latest_version:"", up_to_date:false, url:"https://github.com/RRHTY/tg-channel-sync" }, sendCodeCooldown:0, sendCodeTimer:null, authSubmitting:false, stopping:false, serverAction:"", restartPolling:null, logRetention:null, sysLogs:[], msgLogs:[], sseConnection:null, configSaving:false, notice:{ message:"", type:"info" }, noticeTimer:null }; },
  computed:{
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
