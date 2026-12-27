// 仅在打开时读取，按同一账号、来源和目标处理，数字 ID 使用字符串避免丢失精度。
(() => {
  const api = window.TgcsApi;
  const scopeKey = row => [row.source,row.target,row.owner].join('/');
  const SyncReview = {
    props: ['disabled', 'submit', 'form'],
    data: () => ({ rows:[], selected:[], titles:{}, useOriginal:true, scope:'', tab:'failed', busy:false, error:'', targetId:'', page:0 }),
    computed: {
      routes() {
        const routes = new Map();
        for (const row of this.rows) routes.set(scopeKey(row), row);
        return [...routes.entries()];
      },
      items() { return this.rows.filter(r => scopeKey(r) === this.scope); },
      failed() { return this.items.filter(r => r.status === 'failed'); },
      pending() { return this.items.filter(r => r.status !== 'failed'); },
      list() { return this.tab === 'failed' ? this.failed : this.pending; },
      visible() { return this.list.slice(this.page * 30, this.page * 30 + 30); },
      all() { return this.list.length > 0 && this.list.length === this.selected.length; },
      original() {
        const ids = new Set(this.selected);
        const rows = ids.size ? this.failed.filter(r => ids.has(r.id)) : this.failed;
        const params = rows[0]?.params;
        if (!params) return null;
        const key = JSON.stringify(params);
        return rows.every(row => JSON.stringify(row.params) === key) ? params : null;
      },
      locked() { return this.busy || this.disabled || !this.selected.length; }
    },
    watch: {
      selected(){ this.targetId = this.error = ''; },
      scope(){ this.loadTitles(); }
    },
    methods: {
      async loadTitles() {
        const row = this.items[0];
        if (!row) return;
        const ids = [row.source,row.target].filter(id => id !== '-1' && id !== row.owner);
        await Promise.all(ids.map(async id => {
          this.titles[id] = await window.TgcsUi.chatTitle(id, id.startsWith('-') ? 'channel' : 'private');
        }));
      },
      routeLabel(row) {
        const src = row.owner !== '0' && row.owner === row.source ? this.$t('收藏夹')
          : this.titles[row.source] || (row.mode === 'JSON' ? this.$t('JSON 导入') : row.source);
        const dst = row.target === '-1' ? this.$t('收藏夹') : this.titles[row.target] || row.target;
        return src + ' → ' + dst;
      },
      change(tab) {
        this.useOriginal = true;
        this.tab = tab;
        this.page = 0;
        this.selected = [];
        this.error = this.targetId = '';
      },
      async open(tab,preferred) {
        if (tab) this.tab = tab;
        if (preferred) this.scope = preferred;
        this.titles = {};
        this.$refs.modal.showModal();
        await this.refresh();
      },
      async refresh() {
        this.busy = true;
        this.change(this.tab);
        try {
          this.rows = api.ensureSuccess(await api.getJson('/api/sync/review'), '加载失败').items;
          if (!this.routes.some(([key]) => key === this.scope)) this.scope = this.routes[0]?.[0] || '';
          else this.loadTitles();
          if (!this.list.length) this.change(this.failed.length ? 'failed' : 'pending');
        } catch (e) { this.error = e.message; }
        finally { this.busy = false; }
      },
      async resolve(confirmSent) {
        if (this.locked) return;
        if (!confirmSent && !window.confirm(this.$t('已确认所选消息未送达？解除后可补发，不会立即发送。'))) return;
        const {source,target,owner} = this.items[0];
        this.busy = true;
        try {
          api.ensureSuccess(await api.postJson('/api/sync/review',{
            source,target,owner, target_msg_id: confirmSent ? Number(this.targetId) : null,
            items: this.pending.filter(row => this.selected.includes(row.id)).map(({id,status,stamp}) => ({id,status,stamp}))
          }), '处理失败');
          await this.refresh();
        } catch (e) { this.error = e.message; }
        finally { this.busy = false; }
      },
      async retry() {
        if (this.locked) return;
        const {source,target,owner} = this.items[0];
        const original = this.useOriginal && this.original;
        const question = original ? '按原任务参数补发选中的 {n} 条，忽略起止 ID 和强制发送。'
          : '按当前历史同步参数补发选中的 {n} 条，忽略起止 ID 和强制发送。';
        if (!window.confirm(this.$t(question, {n:this.selected.length}))) return;
        this.busy = true;
        try {
          this.error = await this.submit(original || this.form, {source,target,owner,ids:[...this.selected]});
          if (!this.error) this.$refs.modal.close();
        } finally { this.busy = false; }
      }
    },
    template:`
    <dialog class="review-dialog" aria-labelledby="review-title" ref="modal" @cancel="busy && $event.preventDefault()">
      <header><h3 id="review-title">{{ $t('补发与核对') }}</h3>
        <button type="button" class="text-action" :disabled="busy" @click="$refs.modal.close()">{{ $t('关闭') }}</button></header>
      <p role="alert" class="text-red-600" v-if="error">{{ $tm(error) }}</p>
      <p v-if="busy" role="status">{{ $t('处理中…') }}</p>
      <p v-else-if="!rows.length && !error" class="review-empty">{{ $t('暂无失败或待核对的消息') }}</p>
      <template v-else-if="rows.length">
        <select :aria-label="$t('来源和接收方')" class="input-box" :title="items.length ? items[0].source+' → '+items[0].target : ''" v-model="scope" @change="change(failed.length ? 'failed' : 'pending')">
          <option v-for="[key,row] in routes" :key="key" :value="key">{{ routeLabel(row) }}</option>
        </select>
        <div class="review-tabs">
          <button type="button" v-for="kind in ['failed','pending']" :key="kind" :aria-pressed="tab===kind" @click="change(kind)">
            {{ $t(kind==='failed' ? '可补发' : '待核对') }} · {{ kind==='failed' ? failed.length : pending.length }}
          </button>
          <label v-if="list.length"><input type="checkbox" :checked="all" @change="selected=all ? [] : list.map(row=>row.id)">{{ $t('全选') }}</label>
        </div>
        <p v-if="tab==='pending'">{{ $t('请先核对目标会话。已送达的消息逐条填写目标 ID，未送达的可批量解除。') }}</p>
        <label v-else-if="original" class="review-original" :title="original.json_path">
          <input type="checkbox" v-model="useOriginal" @change="error=''">
          {{ $t('沿用原任务参数') }} <span>{{ original.mode.toUpperCase() }} · {{ $t('间隔 {n} 秒',{n:original.delay}) }}</span>
        </label>
        <p v-else>{{ $t('使用历史同步表单中的来源和接收方。JSON 导入需选择原导出文件。') }}</p>
        <div class="review-list" :key="scope+tab+page">
          <label v-for="row in visible" :key="row.id">
            <input type="checkbox" v-model="selected" :value="row.id">
            <b>#{{ row.id }}</b><span>{{ [row.mode, row.reason ? $tm(row.reason) : $t(row.status==='failed' ? '发送失败' : row.status==='sending' ? '未收到回执' : '待核对')].filter(Boolean).join(' · ') }}</span>
            <time>{{ new Date(row.stamp.replace(' ','T')+'Z').toLocaleString() }}</time>
          </label>
          <p v-if="!list.length" class="review-empty">{{ $t('暂无记录') }}</p>
        </div>
        <div v-if="list.length>30" class="review-pages">
          <button type="button" class="text-action" :disabled="page===0" @click="page--">{{ $t('上一页') }}</button>
          {{ page+1 }} / {{ Math.ceil(list.length/30) }}
          <button type="button" class="text-action" :disabled="(page+1)*30>=list.length" @click="page++">{{ $t('下一页') }}</button>
        </div>
        <footer>
          <span>{{ $t('已选 {n} 条',{n:selected.length}) }}</span>
          <button v-if="tab==='failed'" type="button" class="btn-primary" :disabled="locked" @click="retry">{{ $t('补发所选') }}</button>
          <template v-else>
            <input v-if="selected.length===1" v-model.trim="targetId" class="input-box" inputmode="numeric" :aria-label="$t('目标消息 ID')" :placeholder="$t('目标消息 ID')">
            <button v-if="selected.length===1" type="button" class="btn-secondary" :disabled="locked || !/^[1-9][0-9]{0,9}$/.test(targetId)" @click="resolve(true)">{{ $t('确认已送达') }}</button>
            <button type="button" class="btn-secondary" :disabled="locked" @click="resolve(false)">{{ $t('解除并转入补发') }}</button>
          </template>
        </footer>
      </template>
    </dialog>`
  };
  Object.assign(window.TgcsComponents ||= {}, { SyncReview });
})();
