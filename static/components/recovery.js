// 仅在打开时读取，按同一账号、来源和目标处理，数字 ID 使用字符串避免丢失精度。
(() => {
  const api = window.TgcsApi;
  const scopeKey = row => [row.source,row.target,row.owner].join('/');
  const SyncReview = {
    props: ['disabled'],
    data: () => ({ rows:[], selected:[], scope:'', tab:'failed', busy:false, error:'', targetId:'', page:0 }),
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
      locked() { return this.busy || this.disabled || !this.selected.length; }
    },
    watch: { selected(){ this.targetId = ''; } },
    methods: {
      change(tab) {
        this.tab = tab;
        this.page = 0;
        this.selected = [];
        this.error = this.targetId = '';
      },
      async open() {
        this.$refs.modal.showModal();
        await this.refresh();
      },
      async refresh() {
        this.busy = true;
        this.change(this.tab);
        try {
          this.rows = api.ensureSuccess(await api.getJson('/api/sync/review'), '加载失败').items;
          if (!this.routes.some(([key]) => key === this.scope)) this.scope = this.routes[0]?.[0] || '';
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
      retry() {
        if (this.locked) return;
        const {source,target,owner} = this.items[0];
        if (!window.confirm(this.$t('按当前历史同步参数补发选中的 {n} 条，忽略起止 ID 和强制发送。', {n:this.selected.length}))) return;
        this.$refs.modal.close();
        this.$emit('retry', {source,target,owner,ids:this.selected});
      }
    },
    template:`
    <dialog class="review-dialog" aria-labelledby="review-title" ref="modal">
      <header><h3 id="review-title">{{ $t('补发与核对') }}</h3>
        <button type="button" class="text-action" @click="$refs.modal.close()">{{ $t('关闭') }}</button></header>
      <p role="alert" class="text-red-600" v-if="error">{{ $tm(error) }}</p>
      <p v-if="busy" role="status">{{ $t('处理中…') }}</p>
      <p v-else-if="!rows.length && !error" class="review-empty">{{ $t('暂无失败或待核对的消息') }}</p>
      <template v-else-if="rows.length">
        <select :aria-label="$t('来源和接收方')" class="input-box" v-model="scope" @change="change(failed.length ? 'failed' : 'pending')">
          <option v-for="[key,row] in routes" :key="key" :value="key">{{ row.owner !== '0' && row.owner === row.source ? $t('收藏夹') : row.source }} → {{ row.target === '-1' ? $t('收藏夹') : row.target }}</option>
        </select>
        <div class="review-tabs">
          <button type="button" v-for="kind in ['failed','pending']" :key="kind" :aria-pressed="tab===kind" @click="change(kind)">
            {{ $t(kind==='failed' ? '可补发' : '待核对') }} · {{ kind==='failed' ? failed.length : pending.length }}
          </button>
          <label v-if="list.length"><input type="checkbox" :checked="all" @change="selected=all ? [] : list.map(row=>row.id)">{{ $t('全选') }}</label>
        </div>
        <p v-if="tab==='pending'">{{ $t('请先核对目标会话。已送达的消息逐条填写目标 ID，未送达的可批量解除。') }}</p>
        <p v-else>{{ $t('使用历史同步表单中的来源和接收方。JSON 导入需选择原导出文件。') }}</p>
        <div class="review-list" :key="scope+tab+page">
          <label v-for="row in visible" :key="row.id">
            <input type="checkbox" v-model="selected" :value="row.id">
            <b>#{{ row.id }}</b><span>{{ row.reason || row.mode || $t(row.status==='sending' ? '未收到回执' : '待核对') }}</span>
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
