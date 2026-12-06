// 历史同步表单与任务预设选择；任务提交仍由应用方法处理。
(() => {
  const { FieldGroup, SenderIdentityOptions, HelpHint } = window.TgcsUi;
const SyncPanel = {
  components:{ FieldGroup, SenderIdentityOptions, HelpHint },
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

        <div class="preset-row"><field-group label="预设名称" hint="保存常用任务参数；同名保存会更新预设。预设只保存在当前浏览器，填入后手动开始。"><input v-model.trim="presetName" maxlength="60" class="input-box"></field-group><button type="button" class="btn-secondary" :disabled="!presetName" @click="$emit('save-preset', presetName)">{{ $t('保存当前参数') }}</button></div>
        <div class="preset-row"><field-group label="已保存预设"><select v-model="selectedPreset" @change="presetName = selectedPreset" class="input-box"><option value="">{{ $t('选择预设') }}</option><option v-for="preset in presets" :key="preset.name" :value="preset.name">{{ preset.name }}</option></select></field-group><button type="button" class="btn-secondary" :disabled="!selectedPreset || !(presets || []).some(p => p.name === selectedPreset)" @click="$emit('load-preset', selectedPreset)">{{ $t('填入预设') }}</button><button type="button" class="delete-action" :disabled="!selectedPreset || !(presets || []).some(p => p.name === selectedPreset)" @click="$emit('delete-preset', selectedPreset); selectedPreset = ''; presetName = ''">{{ $t('删除预设') }}</button></div>
      </fieldset>
    </details>
    <fieldset class="form-surface" :disabled="status.is_syncing || starting" :class="{ 'opacity-50': status.is_syncing || starting }">
      <div class="mode-controls"><div class="mode-switch" :aria-label="$t('同步模式')"><button type="button" @click="selectMode('json')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'json' }">{{ $t('JSON 导入') }}</button><button type="button" @click="selectMode('api')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'api' }">{{ $t('API复制') }}</button><button type="button" @click="selectMode('clone')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'clone' }">{{ $t('下载重传') }}</button></div><help-hint label="同步模式" :text="modeHint"></help-hint></div>
      <p v-if="accountInitializing" class="text-sm text-gray-500" role="status">{{ $t('正在连接 Telegram 账号，请稍候…') }}</p>
      <p v-else-if="needsLogin" class="inline-warning">{{ $t('请先登录 Telegram 账号才能使用此功能。') }}<button type="button" class="text-action" @click="$emit('open-settings')">{{ $t('前往设置登录') }}</button></p>
      <div class="sync-basics"><div v-if="form.mode !== 'json'" class="form-row"><field-group label="来源频道"><input v-model="form.source_id" :placeholder="$t('ID 或 t.me 链接')" class="input-box"></field-group><field-group :label="form.target_type === 'saved' ? '接收位置' : '接收频道'"><input v-if="form.target_type !== 'saved'" v-model="form.target_id" :placeholder="$t('ID 或 t.me 链接')" class="input-box"><label class="choice-card destination-choice"><input type="checkbox" v-model="form.target_type" true-value="saved" false-value="channel"><span class="choice-title">{{ $t('保存到我的 Telegram 收藏夹') }}</span></label></field-group></div>
      <div v-else class="form-surface"><field-group :label="form.target_type === 'saved' ? '接收位置' : '接收频道'"><input v-if="form.target_type !== 'saved'" v-model="form.target_id" :placeholder="$t('ID 或 t.me 链接')" class="input-box"><label class="choice-card destination-choice"><input type="checkbox" v-model="form.target_type" true-value="saved" false-value="channel"><span class="choice-title">{{ $t('保存到我的 Telegram 收藏夹') }}</span></label></field-group><field-group label="JSON 文件路径" hint="填写运行本程序的电脑上的文件路径，图片和视频不要移出导出文件夹。Docker 用户请填写容器内路径。"><input v-model="form.json_path" :placeholder="$t('例如 D:/Export/result.json')" class="input-box font-mono text-sm"></field-group></div>

      </div><div v-if="form.mode === 'api' || form.mode === 'clone'" class="form-row sync-range"><field-group label="起始消息 ID"><input v-model="form.start_id" type="number" min="0" :placeholder="$t('留空：从头开始')" class="input-box"></field-group><field-group label="结束消息 ID"><input v-model="form.end_id" type="number" min="0" :placeholder="$t('留空：直到最新')" class="input-box"></field-group></div>
      <div class="sync-options"><div class="form-surface">
        <sender-identity-options v-if="supportsSenderOptions" :sender="form.sender" :fallback-value="form.clone_fallback_to_user" :show-hash-option="supportsHashPerturb" :hash-value="form.hash_perturb" fallback-true-value="1" fallback-false-value="0" hash-true-value="1" hash-false-value="0" @update:sender="form.sender = $event" @update:fallback="form.clone_fallback_to_user = $event" @update:hash="form.hash_perturb = $event"></sender-identity-options>
        <div v-if="form.mode === 'json'" class="form-row"><field-group label="来源频道用户名（可选）"><input v-model="form.json_source_username" :placeholder="$t('@username，用于链接改写')" class="input-box"></field-group><field-group label="相隔多少秒以内的消息合成相册"><input v-model="form.json_media_group_window_seconds" type="number" min="1" step="1" class="input-box"></field-group></div>
        <field-group label="每条消息间隔（秒）"><input v-model="form.delay" type="number" step="0.5" min="0.5" class="input-box"></field-group>
        <label class="choice-card"><input type="checkbox" v-model="form.force_send" true-value="1" false-value="0"><span class="choice-copy-inline"><span class="choice-title">{{ $t('重新发送已同步的消息') }}</span><span class="choice-description">{{ $t('会产生重复消息') }}</span></span></label>
      </div></div>
    </fieldset>
<div class="sync-action-row">    <div v-if="status.is_syncing || status.result" class="progress-shell"><template v-if="status.is_syncing"><div class="sync-progress-meta mb-2 flex justify-between text-xs font-semibold"><span>{{ $t(modeLabel) }}</span><span>{{ status.current }} / {{ status.total }}</span></div><div class="sync-progress-track mb-3"><div class="sync-progress-value" :style="{ width: (status.total > 0 ? status.current / status.total * 100 : 0) + '%' }"></div></div><p class="break-all text-xs text-slate-500">{{ status.current_text ? status.current_text : $t('已跳过 {count} 条', { count:status.skipped || 0 }) }}</p></template><div v-else-if="status.result" role="status" class="text-sm"><p>{{ $t('{result} · 成功 {sent} · 跳过 {skipped} · 失败 {failed}', { result:$t(status.result.label), sent:status.result.sent, skipped:status.result.skipped, failed:status.result.failed }) }}</p><p v-if="status.result.unmapped" class="text-amber-700">{{ $t('{count} 条无法确认是否发送成功；再次运行可能重复发送。', { count:status.result.unmapped }) }}</p><p v-if="status.result.failed_batches" class="text-amber-700">{{ $t('{count} 批消息读取失败，详见日志。', { count:status.result.failed_batches }) }}</p><p v-if="status.result.error" class="break-all text-red-600">{{ $tm(status.result.error) }}</p></div><div v-else class="flex min-h-[56px] items-center text-xs text-slate-400">{{ $t('等待任务') }}</div></div>
<div class="sync-submit">    <button v-if="!status.is_syncing" type="button" :disabled="starting || !connected" @click="$emit('start', form)" class="btn-primary">{{ $t(starting ? '启动中…' : (!connected ? '等待连接恢复' : '开始同步')) }}</button><button v-else-if="stopping" type="button" class="btn-primary !bg-red-600">{{ $t('正在停止') }}<span class="dot-anim"></span></button><button v-else type="button" :disabled="!connected" @click="$emit('stop')" class="btn-primary !bg-red-600">{{ $t('停止同步') }}</button>
</div></div>  </div>`
};

  Object.assign(window.TgcsComponents ||= {}, { SyncPanel });
})();
