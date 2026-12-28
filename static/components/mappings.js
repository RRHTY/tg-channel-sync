// 频道映射的新增、编辑与启停表单。
(() => {
  const { AppCard, FieldGroup, MappingOptionBadges, EmptyState, HelpHint } = window.TgcsUi;
const ChannelMapping = {
  props:["mappings", "saveMapping", "updateMapping"],
  components:{ ChatName:window.TgcsUi.ChatName, AppCard, FieldGroup, MappingOptionBadges, EmptyState, HelpHint, ChatEndpoint:window.TgcsUi.ChatEndpoint },
  data(){ return { source_topic_id:0, target_topic_id:0, source_topic_title:"", target_topic_title:"", source:"", target:"", source_type:"channel", target_type:"channel", realtime_sender:"bot", realtime_fallback_to_user:true, realtime_hash_perturb:false, saving:false, adding:false, editing:null, editForm:{}, actionKey:"" }; },
  computed:{
    mappingCount(){ return this.mappings?.mappings?.length || 0; },
    accountRoute(){ return this.source_type !== "channel" || this.target_type === "private"; },
  },
  methods:{
    toggleAdd(){
      if(this.saving) return;
      this.adding = !this.adding;
      if(this.adding) this.$nextTick(() => this.$el.querySelector('.mapping-form input')?.focus());
    },
    async saveRule(){
      if(this.saving) return;
      if(this.source_type === "saved" && this.target_type === "saved"){
        this.$emit("log-error", "来源和接收方不能相同"); return;
      }
      if((this.source_type !== "saved" && !this.source.trim()) || (this.target_type !== "saved" && !this.target.trim())){
        this.$emit("log-error", "请填写来源和接收方"); return;
      }
      const problem = await this.$refs?.target?.validate();
      if(problem){ this.$emit("log-error", problem); return; }
      this.saving = true;
      try {
        const saved = await this.saveMapping(this.source, this.target, {
          realtime_sender: this.source_type !== "channel" || this.target_type !== "channel" ? "user" : this.realtime_sender,
          realtime_fallback_to_user: this.realtime_fallback_to_user ? "1" : "0",
          realtime_hash_perturb: !this.accountRoute && this.realtime_hash_perturb ? "1" : "0",
          source_type: this.source_type, target_type: this.target_type,
          source_topic_id:this.source_topic_id, target_topic_id:this.target_topic_id,
        });
        if(saved){
          this.source = this.target = this.source_topic_title = this.target_topic_title = "";
          this.source_topic_id = this.target_topic_id = 0;
          this.adding = false;
        }
      } finally { this.saving = false; }
    },
    edit(item){
      if(this.saving) return;
      this.editing = item;
      this.editForm = {
        source_topic_id:item.source_topic_id || 0, target_topic_id:item.target_topic_id || 0,
        source_topic_title:item.source_topic_title || '', target_topic_title:item.target_topic_title || '',
        source_title:item.source_title, target_title:item.target_title,
        realtime_sender:item.realtime_sender, realtime_fallback_to_user:item.realtime_fallback_to_user,
        realtime_hash_perturb:item.realtime_hash_perturb };
    },
    async saveEdit(){
      if(this.saving || !this.editing) return;
      const item = this.editing;
      this.saving = true;
      try {
        const {source_topic_title, target_topic_title, ...changes} = this.editForm;
        if(await this.updateMapping(item, changes) && this.editing === item) this.editing = null;
      }
      finally { this.saving = false; }
    },
    async toggle(item){
      this.actionKey = String(item.rule_id || (item.source_id + ":" + item.target_id));
      try { await this.updateMapping(item, { enabled: !item.enabled }); }
      finally { this.actionKey = ""; }
    },
    remove(item){
      if(window.confirm(this.$t("删除这条自动同步？已经发出的消息和同步记录都会保留。"))) this.$emit("del", item.source_id, item.target_id, item.rule_id);
    }
  },
  template:`
    <app-card class="mapping-workspace">
      <div class="panel-heading"><div class="heading-with-help"><h2 class="panel-title">{{ $t('自动同步') }}</h2><help-hint label="暂停期间的消息怎么办？" text="正在发送的消息不会撤回。用 Telegram 账号读取的公开频道会在恢复后补齐；由机器人接收的消息，需要手动运行历史同步来补齐。"></help-hint></div><div class="workspace-heading-actions"><span class="field-badge field-badge-muted">{{ $t('{count} 条', { count:mappingCount }) }}</span><button type="button" class="mapping-add-toggle" :class="adding ? 'btn-secondary' : 'btn-primary'" :disabled="saving" :aria-expanded="adding" aria-controls="mapping-add-form" @click="toggleAdd"><svg v-if="!adding" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke-linecap="round"/></svg>{{ $t(adding ? '取消添加' : '新增同步') }}</button></div></div>
      <fieldset v-show="adding" id="mapping-add-form" class="mapping-form" :disabled="saving" :aria-busy="saving">
        <div class="form-row">
          <chat-endpoint label="来源" :source="true" v-model:topic="source_topic_id" v-model:topic-title="source_topic_title" v-model:kind="source_type" v-model="source"></chat-endpoint>
          <chat-endpoint label="接收方" ref="target" v-model:topic="target_topic_id" v-model:topic-title="target_topic_title" v-model:kind="target_type" v-model="target"></chat-endpoint>
        </div>

        <div v-if="source_topic_id || target_topic_id" class="topic-route">
          <span><chat-name :kind="source_type" :value="source"></chat-name> <b v-if="source_topic_id">#{{source_topic_title || source_topic_id}}</b></span> →
          <span><chat-name :kind="target_type" :value="target"></chat-name> <b v-if="target_topic_id">#{{target_topic_title || target_topic_id}}</b></span>
        </div>
        <div class="sync-options">
          <div class="form-stack">
            <field-group v-if="!accountRoute && target_type === 'channel'" label="用谁发送"><select v-model="realtime_sender" class="input-box"><option value="bot">{{ $t('机器人') }}</option><option value="user">{{ $t('Telegram 账号') }}</option></select></field-group>
            <div v-if="accountRoute" class="heading-with-help">{{ $t('Telegram 账号读取') }}<help-hint label="自动同步" text="双向同步请分别添加两个方向。自动同步会跳过已转发到该会话的消息。"></help-hint></div>
            <label v-if="!accountRoute" class="identity-option"><input type="checkbox" v-model="realtime_fallback_to_user">{{ $t('机器人无法读取或发送时，改用 Telegram 账号') }}</label>
            <label v-if="!accountRoute" class="identity-option"><input type="checkbox" v-model="realtime_hash_perturb">{{ $t('修改图片和视频的哈希（画面不变）') }}</label>
          </div>
        </div>
        <button @click="saveRule" :disabled="saving" class="btn-primary">{{ $t(saving ? '保存中…' : '添加同步') }}</button>
      </fieldset>
      <div v-show="mappingCount || !adding" class="mapping-scroll mt-4 space-y-2">
        <article v-for="item in mappings.mappings || []" :key="item.rule_id || (item.source_id + ':' + item.target_id)" class="mapping-entry" :class="{ 'mapping-paused': !item.enabled }">
          <div class="mapping-route"><strong :title="item.source_id">{{ item.source_title || item.source_id }}<span class="topic-tag" v-if="item.source_topic_id"> #{{item.source_topic_title || item.source_topic_id}}</span></strong><span aria-hidden="true">→</span><strong :title="item.target_id">{{ item.target_title || item.target_id }}<span class="topic-tag" v-if="item.target_topic_id"> #{{item.target_topic_title || item.target_topic_id}}</span></strong></div>
          <div class="mapping-meta"><span>{{ $t(item.enabled ? '已启用' : '已暂停') }}</span><span>{{ $t(item.source_mode === 'public_user' ? 'Telegram 账号读取' : '机器人接收') }}</span></div>
          <div class="inline-actions">
            <button @click="$emit('use', item)">{{ $t('填入历史同步') }}</button><button :disabled="saving" @click="edit(item)">{{ $t('编辑') }}</button>
            <button :disabled="!!actionKey" @click="toggle(item)">{{ $t(item.enabled ? '暂停' : '恢复') }}</button><button @click="remove(item)" class="danger-text">{{ $t('删除') }}</button>
          </div>
          <fieldset v-if="editing && editing.rule_id === item.rule_id" class="mapping-editor form-stack" :disabled="saving" :aria-busy="saving">
            <div class="form-row edit-topics">
              <chat-endpoint label="来源" :fixed="true" :source="true" :kind="item.source_type" :model-value="String(item.source_id)"
                v-model:topic="editForm.source_topic_id" v-model:topic-title="editForm.source_topic_title"></chat-endpoint>
              <chat-endpoint label="接收方" :fixed="true" :kind="item.target_type" :model-value="String(item.target_id)"
                v-model:topic="editForm.target_topic_id" v-model:topic-title="editForm.target_topic_title"></chat-endpoint>
            </div>
            <p v-if="editForm.source_topic_id!==item.source_topic_id || editForm.target_topic_id!==item.target_topic_id" class="inline-warning">{{ $t('修改话题后按新规则接收新消息，已发送记录保留。') }}</p>
            <div class="form-row"><field-group label="来源备注"><input v-model="editForm.source_title" maxlength="100" class="input-box"></field-group><field-group label="接收方备注"><input v-model="editForm.target_title" maxlength="100" class="input-box"></field-group></div>
            <field-group label="用谁发送"><select v-model="editForm.realtime_sender" :disabled="item.source_mode === 'public_user' || item.target_type === 'saved'" class="input-box"><option value="bot">{{ $t('机器人') }}</option><option value="user">{{ $t('Telegram 账号') }}</option></select></field-group>
            <label v-if="item.source_mode === 'bot'" class="identity-option"><input type="checkbox" v-model="editForm.realtime_fallback_to_user">{{ $t('机器人发送失败时，改用 Telegram 账号') }}</label>
            <label v-if="item.source_mode === 'bot'" class="identity-option"><input type="checkbox" v-model="editForm.realtime_hash_perturb">{{ $t('修改图片和视频的哈希（画面不变）') }}</label>
            <div class="inline-actions"><button :disabled="saving" @click="saveEdit">{{ $t(saving ? '保存中…' : '保存修改') }}</button><button :disabled="saving" @click="editing=null">{{ $t('取消') }}</button></div>
          </fieldset>
        </article>
        <empty-state v-if="!mappingCount" text="选择来源和接收方，自动转发新消息。"></empty-state>
      </div>
    </app-card>
  `
};

  Object.assign(window.TgcsComponents ||= {}, { ChannelMapping });
})();
