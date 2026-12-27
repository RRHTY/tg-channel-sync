// 过滤规则编辑与预览；未保存草稿不影响已保存规则链。
(() => {
  const { FieldGroup, HelpHint } = window.TgcsUi;
const GlobalFilters = {
  props:["settings","rules","newRule","saving","updateRule","moveRule"],
  components:{ FieldGroup, HelpHint },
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
      <div class="grid grid-cols-2 gap-2 sm:grid-cols-4 mb-3"><label v-for="(label, key) in typeLabels" :key="key" class="choice-card !p-2"><input type="checkbox" v-model="settings[key]" true-value="1" false-value="0"><span class="choice-title">{{ $t(label) }}</span></label></div>
      <button @click="$emit('save-settings', settings)" class="btn-secondary">{{ $t('保存选择') }}</button>
    </div>
    <div class="card">
      <div class="panel-heading"><div class="heading-with-help"><h2 class="panel-title">{{ $t('内容过滤（正则）') }}</h2><help-hint label="内容过滤（正则）" text="规则按列表顺序执行；相册中有一条被屏蔽，整组都会跳过。"></help-hint></div><span class="field-badge field-badge-muted">{{ $t('{count} 条', { count:ruleCount }) }}</span></div>
      <fieldset class="filter-form mb-3" :disabled="saving" :aria-busy="saving">
        <field-group label="规则类型"><select v-model="newRule.rule_type" class="input-box"><option value="replace">{{ $t('替换文本') }}</option><option value="drop">{{ $t('屏蔽消息') }}</option></select></field-group>
        <field-group label="正则表达式"><input v-model="newRule.pattern" maxlength="1000" type="text" :placeholder="$t('例如：广告|推广')" class="input-box font-mono"></field-group>
        <field-group v-if="newRule.rule_type === 'replace'" label="替换内容" hint="留空则删除匹配到的文字"><input v-model="newRule.replacement" maxlength="1000" type="text" class="input-box"></field-group>
        <label class="identity-option text-xs text-slate-600"><input type="checkbox" v-model="newRule.is_case_sensitive" :true-value="1" :false-value="0">{{ $t('区分大小写') }}</label>
        <div class="rule-form-actions"><button @click="saveRule" :disabled="saving || !newRule.pattern" class="btn-primary">{{ $t(saving ? '保存中…' : (editingId ? '保存规则' : '添加规则')) }}</button><button v-if="editingId" type="button" class="btn-secondary" @click="cancelEdit">{{ $t('取消编辑') }}</button></div>
      </fieldset>
      <details class="compact-details mb-3"><summary>{{ $t('试一下这条规则') }}</summary><div class="form-surface">
        <textarea v-model="previewText" maxlength="4000" rows="3" :aria-label="$t('预览文本')" :placeholder="$t('粘贴一段示例文本…')" class="input-box"></textarea>
        <input v-model="previewFile" maxlength="255" :aria-label="$t('预览文件名')" :placeholder="$t('文件名（可选，例如 video.mp4）')" class="input-box">
        <div class="preview-actions">
          <div class="help-action"><button type="button" @click="preview" :disabled="previewBusy || !newRule.pattern" class="btn-secondary">{{ $t(previewBusy ? '预览中…' : '查看结果') }}</button><help-hint label="查看结果" text="只测试上方这条规则，不会保存或发送消息。带格式的文字按 HTML 匹配。"></help-hint></div>
          <div class="help-action"><button type="button" @click="previewChain" :disabled="previewBusy || saving" class="btn-secondary">{{ $t('测试全部已保存规则') }}</button><help-hint label="测试全部已保存规则" text="全部规则按列表顺序执行，忽略已停用规则和未保存的修改。"></help-hint></div>
        </div>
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

  Object.assign(window.TgcsComponents ||= {}, { GlobalFilters });
})();
