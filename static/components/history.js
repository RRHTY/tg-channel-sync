// 历史同步表单与任务预设选择；任务提交仍由应用方法处理。
(() => {
  const { FieldGroup, SenderIdentityOptions, HelpHint } = window.TgcsUi;
const SyncPanel = {
  components:{ ChatName:window.TgcsUi.ChatName, SyncReview:window.TgcsComponents.SyncReview, FieldGroup, SenderIdentityOptions, HelpHint, ChatEndpoint:window.TgcsUi.ChatEndpoint },
  props:["submit","savePreset","status","form","stopping","starting","userAuth","hasLastParams","connected","presets"],
  data(){ return { hashPerturbByMode:{ clone:null, json:null }, presetName:'', selectedPreset:'', showPresets:false, editingPath:false, formError:'', badField:'' }; },
  watch:{
    form:{deep:true, handler(){ this.formError = this.badField = ''; }},
    'status.is_syncing'(busy){ if(busy) this.showPresets = false; }
  },
  computed:{
    active(){ return this.status.params || this.form; },
    pathName(){ return this.basename(this.form.json_path); },
    stateLabel(){ return this.stopping ? '正在停止' : window.TgcsUi.taskStateLabel(this.status); },
    senderLabel(){
      const {mode, source_type, target_type, sender} = this.active;
      const accountOnly = mode === 'api' || target_type !== 'channel' || (mode === 'clone' && source_type !== 'channel');
      return accountOnly || sender === 'user' ? 'Telegram 账号' : '机器人';
    },
    modeLabel(){ return {api:'API复制', clone:'下载重传', json:'导入聊天记录', public:'公开频道同步', dialog:'自动同步'}[String(this.status.mode || '').toLowerCase()] || ''; },
    supportsSenderOptions(){ return (this.form.mode === "json" || (this.form.mode === "clone" && this.form.source_type === "channel")) && this.form.target_type === "channel"; },
    supportsHashPerturb(){ return this.form.mode === "json" || this.form.mode === "clone"; },
    modeHint(){ return { api:"通过 Telegram API 复制旧消息，无需下载文件。", clone:"下载文件后重新上传，可修改图片和视频的哈希（文件指纹）。", json:"导入 Telegram 电脑版导出的聊天记录。" }[this.form.mode]; },
    requiresAccount(){ return this.form.mode !== "json" || this.form.sender === "user" || this.form.target_type !== "channel"; },
    accountInitializing(){ return this.requiresAccount && this.userAuth?.status === "initializing"; },
    needsLogin(){ return this.requiresAccount && !this.accountInitializing && this.userAuth?.status !== "authorized"; }
  },
  methods:{
    basename(path){ return String(path || '').split(/[\\/]/).pop(); },
    saveCurrent(){
      const name=this.presetName.trim();
      if (name && this.savePreset(name)) this.selectedPreset = name;
    },
    async begin(){
      this.formError = this.badField = '';
      const problem = await this.$refs?.target?.validate();
      if (problem) { this.badField = 'route'; this.formError = problem; return; }
      const message = await this.submit(this.form);
      if (!message) return;
      this.badField = /文件|JSON|接收方|目标|源频道|来源/.test(message) ? 'route'
        : /起始|结束|消息 ID/.test(message) ? 'range' : /间隔|延时/.test(message) ? 'delay' : 'submit';
      this.formError = message;
      await this.$nextTick();
      this.$el.querySelector('.form-error')?.scrollIntoView({block:'nearest'});
    },
    duration(seconds){ return [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(n => String(n).padStart(2,"0")).join(":"); },
    selectMode(mode){
      const currentMode = this.form.mode;
      if(currentMode === "clone" || currentMode === "json") this.hashPerturbByMode[currentMode] = this.form.hash_perturb;
      if ((mode === 'json') !== (currentMode === 'json')) {
        this.form.source_topic_id = 0;
        this.form.source_topic_title = '';
      }
      this.form.mode = mode;
      if(mode === "clone" || mode === "json"){
        this.form.hash_perturb = this.hashPerturbByMode[mode] ?? "1";
      }
    }
  },
  template:`<div class="card history-workspace" id="history-sync">
    <div class="panel-heading">
      <h2 class="panel-title">{{ $t('历史同步') }}</h2>
      <div class="workspace-heading-actions" aria-live="polite" aria-atomic="true">
        <span v-if="status.is_syncing" class="field-badge">{{ $t(stateLabel) }}</span>
        <button v-else-if="status.review_count > 0" type="button" class="review-trigger"
          :disabled="!connected || starting" aria-haspopup="dialog"
          @click="$refs.review.open(status.result?.failed ? 'failed' : 'pending', status.last_scope)">
          {{ $t('异常处理') }} · {{ status.review_count }}
        </button>
      </div>
    </div>
    <sync-review ref="review" :disabled="!connected || starting || status.is_syncing" :form="form" :submit="submit"></sync-review>
    <div v-if="status.is_syncing" class="task-summary">
      <div class="task-route">
        <span v-if="active.mode==='json'" class="chat-name" :title="active.json_path">{{ basename(active.json_path) }}</span>
        <chat-name v-else :kind="active.source_type" :value="active.source_id"></chat-name>
        <span v-if="active.source_topic_id">#{{active.source_topic_title || active.source_topic_id}}</span>
        <span aria-hidden="true">→</span>
        <chat-name :kind="active.target_type" :value="active.target_id"></chat-name>
        <span v-if="active.target_topic_id">#{{active.target_topic_title || active.target_topic_id}}</span>
      </div>
      <div class="task-stats">
        <span v-if="status.retry_count">{{ $t('补发 {n} 条',{n:status.retry_count}) }}</span>
        <span v-else-if="active.mode!=='json'">{{ active.start_id || $t('从头开始') }} – {{ active.end_id || $t('最新') }}</span>
        <span>{{ $t('间隔 {n} 秒',{n:active.delay}) }}</span>
        <span>{{ $t(senderLabel) }}</span>
      </div>
    </div>
    <template v-else>
    <div class="compact-details history-presets" :class="{'is-open':showPresets}">
      <div class="history-tools">
        <button type="button" class="preset-toggle" aria-controls="sync-presets" :aria-expanded="showPresets" @click="showPresets=!showPresets">{{ $t('任务预设') }}</button>
        <div v-if="hasLastParams" class="history-shortcuts">
          <button type="button" :disabled="starting" :title="$t('记录只保存在这个浏览器中')" @click="$emit('restore')" class="text-action">{{ $t('沿用上次填写内容') }}</button>
          <button type="button" :disabled="starting" @click="$emit('forget')" class="text-action">{{ $t('清除记录') }}</button>
        </div>
      </div>
      <fieldset id="sync-presets" v-show="showPresets" class="form-surface preset-panel" :disabled="starting">
        <div class="preset-row"><field-group label="预设名称" hint="保存常用任务参数；同名保存会更新预设。预设只保存在当前浏览器，填入后手动开始。"><input v-model.trim="presetName" maxlength="60" class="input-box"></field-group><button type="button" class="btn-secondary" :disabled="!presetName" @click="saveCurrent">{{ $t('保存当前参数') }}</button></div>
        <div class="preset-row"><field-group label="已保存预设"><select v-model="selectedPreset" @change="presetName = selectedPreset" class="input-box"><option value="">{{ $t('选择预设') }}</option><option v-for="preset in presets" :key="preset.name" :value="preset.name">{{ preset.name }}</option></select></field-group><button type="button" class="btn-secondary" :disabled="!selectedPreset || !(presets || []).some(p => p.name === selectedPreset)" @click="$emit('load-preset', selectedPreset)">{{ $t('填入预设') }}</button><button type="button" class="delete-action" :disabled="!selectedPreset || !(presets || []).some(p => p.name === selectedPreset)" @click="$emit('delete-preset', selectedPreset); selectedPreset = ''; presetName = ''">{{ $t('删除预设') }}</button></div>
      </fieldset>
    </div>
    <fieldset class="form-surface" :disabled="status.is_syncing || starting">
      <div class="mode-controls"><div class="mode-switch" :aria-label="$t('同步模式')"><button type="button" @click="selectMode('json')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'json' }">{{ $t('JSON 导入') }}</button><button type="button" @click="selectMode('api')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'api' }">{{ $t('API复制') }}</button><button type="button" @click="selectMode('clone')" class="mode-button" :class="{ 'mode-button-active': form.mode === 'clone' }">{{ $t('下载重传') }}</button></div><help-hint label="同步模式" :text="modeHint"></help-hint></div>
      <p v-if="accountInitializing" class="text-sm text-gray-500" role="status">{{ $t('正在连接 Telegram 账号，请稍候…') }}</p>
      <p v-else-if="needsLogin" class="inline-warning">{{ $t('请先登录 Telegram 账号才能使用此功能。') }}<button type="button" class="text-action" @click="$emit('open-settings')">{{ $t('前往设置登录') }}</button></p>
      <div class="sync-basics"><div class="form-row">
        <chat-endpoint v-if="form.mode !== 'json'" label="来源" :source="true" v-model:topic="form.source_topic_id" v-model:topic-title="form.source_topic_title"
          @changed="form.start_id = form.end_id = ''; form.force_send = '0'" v-model:kind="form.source_type" v-model="form.source_id"></chat-endpoint>
        <field-group v-else label="JSON 文件路径" hint="填写运行本程序的电脑上的文件路径，图片和视频不要移出导出文件夹。Docker 用户请填写容器内路径。"><input :value="editingPath ? form.json_path : pathName" :title="form.json_path" @focus="editingPath=true" @blur="editingPath=false" @input="form.json_path=$event.target.value" :placeholder="$t('例如 D:/Export/result.json')" class="input-box font-mono text-sm"></field-group>
        <chat-endpoint label="接收方" ref="target" v-model:topic="form.target_topic_id" v-model:topic-title="form.target_topic_title" v-model:kind="form.target_type" v-model="form.target_id"></chat-endpoint>
      </div>
        <div v-if="form.mode==='json'" class="json-topic-field">
          <field-group label="来源话题 ID（可选）" hint="仅适用于带 topic_id 或 message_thread_id 的导出。普通回复 ID 不是话题 ID。">
            <input class="input-box" type="number" min="1" :value="form.source_topic_id || ''" @input="form.source_topic_id=Number($event.target.value)" :placeholder="$t('留空导入全部')">
          </field-group>
        </div>
        <div v-if="form.source_topic_id || form.target_topic_id" class="topic-route">
          <span><template v-if="form.mode==='json'">{{pathName}}</template><chat-name v-else :kind="form.source_type" :value="form.source_id"></chat-name> <b v-if="form.source_topic_id">#{{form.source_topic_title || form.source_topic_id}}</b></span> →
          <span><chat-name :kind="form.target_type" :value="form.target_id"></chat-name> <b v-if="form.target_topic_id">#{{form.target_topic_title || form.target_topic_id}}</b></span>
        </div>
        <p v-if="badField==='route'" class="form-error" role="alert">{{ $tm(formError) }}</p>
      </div><div v-if="form.mode === 'api' || form.mode === 'clone'" class="form-row sync-range"><field-group label="起始消息 ID"><input v-model="form.start_id" type="number" min="0" :placeholder="$t('留空：从头开始')" class="input-box"></field-group><field-group label="结束消息 ID"><input v-model="form.end_id" type="number" min="0" :placeholder="$t('留空：直到最新')" class="input-box"></field-group></div>
      <p v-if="badField==='range'" class="form-error" role="alert">{{ $tm(formError) }}</p>
      <div class="sync-options"><div class="form-surface">
        <sender-identity-options v-if="supportsSenderOptions" :sender="form.sender" :fallback-value="form.clone_fallback_to_user" :show-hash-option="supportsHashPerturb" :hash-value="form.hash_perturb" fallback-true-value="1" fallback-false-value="0" hash-true-value="1" hash-false-value="0" @update:sender="form.sender = $event" @update:fallback="form.clone_fallback_to_user = $event" @update:hash="form.hash_perturb = $event"></sender-identity-options>
        <div v-if="form.mode === 'json'" class="form-row"><field-group label="来源频道用户名（可选）"><input v-model="form.json_source_username" :placeholder="$t('@username，用于链接改写')" class="input-box"></field-group><field-group label="相隔多少秒以内的消息合成相册"><input v-model="form.json_media_group_window_seconds" type="number" min="1" step="1" class="input-box"></field-group></div>
        <div class="history-options-inline">
        <field-group label="每条消息间隔（秒）"><input v-model="form.delay" type="number" step="0.5" min="0.5" class="input-box"></field-group>
        <label class="choice-card"><input type="checkbox" v-model="form.force_send" true-value="1" false-value="0"><span class="choice-copy-inline"><span class="choice-title">{{ $t('重发已同步消息') }}</span></span><help-hint label="重新发送已同步的消息" text="会产生重复消息"></help-hint></label>
        </div>
        <p v-if="badField==='delay'" class="form-error" role="alert">{{ $tm(formError) }}</p>
      </div></div>
    </fieldset>
    <p v-if="formError && badField==='submit'" class="form-error" role="alert">{{ $tm(formError) }}</p>
    </template>
    <div class="sync-action-row">
      <div v-if="status.is_syncing || status.result" class="progress-shell">
        <template v-if="status.is_syncing">
          <div class="task-stats">
            <b>{{ $t(status.retrying ? '补发' : modeLabel) }} · {{ status.completed ?? status.current }}<template v-if="!status.discovering && status.total"> / {{ status.total }}</template></b>
            <span>{{ $t('已发送') }} {{ status.sent || 0 }}</span>
            <span>{{ $t('跳过') }} {{ status.skipped || 0 }}</span>
            <span :class="{'text-red-600':status.failed}">{{ $t('未发送') }} {{ status.failed || 0 }}</span>
            <span v-if="status.unmapped">{{ $t('回执异常') }} {{ status.unmapped }}</span>
          </div>
          <div v-if="status.total && !status.discovering" class="sync-progress-track"><div class="sync-progress-value" :style="{width:Math.min(100,100*(status.completed ?? status.current)/status.total)+'%'}"></div></div>
          <div class="task-stats task-time">
            <span>{{ $t('用时') }} {{ duration(status.elapsed || 0) }}</span>
            <span v-if="status.per_minute">{{ $t('{n} 条/分',{n:status.per_minute}) }}</span>
            <span v-if="status.eta != null">{{ $t('预计剩余') }} {{ duration(status.eta) }}</span>
            <span class="task-detail" :title="status.current_text">{{ status.paused ? $t('已暂停') : status.current_text }}</span>
          </div>
        </template>
        <div v-else-if="status.result" role="status" class="text-sm">
          <p>{{ $t('{result} · 已发送 {sent} · 跳过 {skipped} · 未发送 {failed}', { result:$t(status.result.label), sent:status.result.sent, skipped:status.result.skipped, failed:status.result.failed }) }}</p>
          <p v-if="status.result.unmapped" class="text-amber-700">{{ $t('{count} 条消息回执异常，未自动重发。', { count:status.result.unmapped }) }}</p>
          <p v-if="status.result.failed_batches" class="text-amber-700">{{ $t('{count} 批消息读取异常。可在异常处理中选择未读 ID 补发，空号会自动跳过。', { count:status.result.failed_batches }) }}</p>
          <p v-if="status.result.error" class="break-all text-red-600">{{ $tm(status.result.error) }}</p>
        </div>
      </div>
      <div class="sync-submit" :class="{ 'task-controls':status.is_syncing && !stopping }">
    <button v-if="status.is_syncing && !stopping" type="button" class="btn-secondary" :disabled="!connected || status.starting || status.stop_requested || status.paused !== status.pause_requested" @click="$emit('pause', !status.pause_requested)">{{ $t(status.paused ? (status.pause_requested ? '继续' : '正在继续') : status.pause_requested ? '正在暂停' : '暂停') }}</button>
    <button v-if="!status.is_syncing" type="button" :disabled="starting || !connected" @click="begin" class="btn-primary">{{ $t(starting ? '启动中…' : (!connected ? '等待连接恢复' : '开始同步')) }}</button><button v-else-if="stopping" type="button" class="btn-primary !bg-red-600">{{ $t('正在停止') }}<span class="dot-anim"></span></button><button v-else type="button" :disabled="!connected" @click="$emit('stop')" class="btn-secondary task-stop">{{ $t('停止同步') }}</button>
      </div>
    </div>
  </div>`
};

  Object.assign(window.TgcsComponents ||= {}, { SyncPanel });
})();
