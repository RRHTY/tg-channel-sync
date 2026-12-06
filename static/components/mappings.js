// 频道映射的新增、编辑与启停表单。
(() => {
  const { AppCard, FieldGroup, MappingOptionBadges, EmptyState } = window.TgcsUi;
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

  Object.assign(window.TgcsComponents ||= {}, { ChannelMapping });
})();
