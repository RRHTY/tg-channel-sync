// 话题列表仅在打开弹窗时加载。输入名称先过滤本页，回车或点击搜索才访问 Telegram。
(() => {
  function parseLink(input) {
    const match = String(input || '').trim().match(/^(?:https?:\/\/)?t\.me\/(c\/\d+|[A-Za-z]\w*)\/(\d+)(?:\/(\d+))?\/?(?:\?([^#]*))?(?:#.*)?$/i);
    if (!match) return null;
    const [, group, first, second, query] = match;
    const tid = second ? first : new URLSearchParams(query || '').get('thread');
    // 只有一个数字时可能只是普通消息链接，不能把消息 ID 当成话题。
    return {group: group.startsWith('c/') ? '-100'+group.slice(2) : '@'+group, topic: Number(tid) || 0};
  }

  const TopicField = {
    props: ['chat', 'source', 'topic', 'title', 'label', 'reference'],
    emits: ['choose'],
    data: () => ({rows: [], query: '', pageQuery: '', next: null, error: '', loading: false, generation: 0}),
    computed: {
      heading() { return this.$t(this.source ? '来源话题' : '接收话题'); },
      selected() {
        if (!Number(this.topic)) return this.$t(this.source ? '全部话题' : '请选择接收话题');
        if (Number(this.topic) === 1) return this.$t('主话题');
        return this.title || '#' + this.topic;
      },
      manual() {
        const raw = this.query.trim().replace(/^#/,'');
        const link = parseLink(raw);
        if (link) {
          const refs = [this.chat.id, this.reference, this.chat.username && '@' + this.chat.username];
          if (!refs.some(ref => String(ref || '').toLowerCase() === link.group.toLowerCase())) return -1;
          return link.topic || -2;
        }
        return /^\d+$/.test(raw) && Number(raw) <= 2147483647 ? Number(raw) : 0;
      },
      visible() {
        const query = this.query.trim().toLowerCase();
        const rows = this.rows.slice();
        if (!rows.some(t => t.id === 1)) rows.unshift({id:1, title:this.$t('主话题')});
        if (this.source) rows.unshift({id:0, title:this.$t('全部话题')});
        if (this.manual) return rows.filter(t => t.id === this.manual);
        return rows.filter(t => !query || t.title.toLowerCase().includes(query) ||
          (t.id === 1 && this.$t('主话题').toLowerCase().includes(query)));
      },
    },
    watch: {
      'chat.id'() { this.cancel(); this.$refs.dialog?.close(); },
    },
    beforeUnmount(){ this.cancel(); },
    methods: {
      cancel(){ this.generation++; this.loading = false; },
      open(){
        this.rows = [];
        this.query = '';
        this.next = null;
        this.$refs.dialog.showModal();
        this.load();
      },
      async load(more = false, refresh = false) {
        const seq = ++this.generation;
        this.error = '';
        if (!this.chat.id) { this.error = this.$t('请填写话题 ID'); return; }
        const q = this.query.trim();
        this.loading = true;
        try {
          const args = {chat_id:this.chat.id, q, ...(more ? this.next : {}), refresh};
          const api = window.TgcsApi;
          const page = api.ensureSuccess(await api.getJson('/api/forum_topics?' + new URLSearchParams(args)), '获取话题失败');
          if (seq !== this.generation) return;
          const rows = more ? [...this.rows, ...page.topics] : page.topics;
          this.rows = [...new Map(rows.map(t => [t.id, t])).values()];
          this.next = page.next;
          this.pageQuery = q;
        } catch (err) {
          if (seq === this.generation) this.error = this.$tm(err.message);
        } finally {
          if (seq === this.generation) this.loading = false;
        }
      },
      search(){
        if (!this.manual) return this.load();
        const row = this.visible[0];
        if (this.manual > 0 && (this.source || !(row?.closed || row?.hidden))) this.choose(this.manual, row?.title);
      },
      choose(id, title = ''){
        this.$emit('choose', id, title);
        this.$refs.dialog.close();
      },
    },
    template: `<div class="forum-field">
      <button class="input-box forum-choice" type="button" aria-haspopup="dialog" @click="open">
        <span class="forum-label">{{ heading }}</span>
        <strong :title="selected">{{ selected }}</strong>
        <small v-if="topic && title && Number(topic)>1">#{{ topic }}</small>
        <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true"><path d="m5 8 5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>
      </button>
      <dialog class="forum-dialog" ref="dialog" :aria-label="heading" @close="cancel">
        <header><h3>{{ heading }}</h3><button type="button" class="text-action" @click="$refs.dialog.close()">{{ $t('关闭') }}</button></header>
        <div class="forum-group">{{ chat.title || reference }}</div>
        <div class="forum-search">
          <input class="input-box" autofocus type="search" v-model="query" maxlength="128"
            :placeholder="$t('搜索名称、输入 ID 或粘贴话题消息链接')" :aria-label="$t('搜索话题')" @keydown.enter.prevent="search">
          <button type="button" class="btn-secondary" @click="search" :disabled="!!manual || loading">{{ $t('搜索') }}</button>
        </div>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <p v-if="manual<0" class="form-error" role="alert">{{ $t(manual===-1?'链接不属于当前会话':'链接中没有话题 ID') }}</p>
        <div class="forum-choices">
          <button type="button" v-for="t in visible" :key="t.id" :aria-pressed="Number(topic)===t.id && (source || t.id>0)"
            :disabled="!source && (t.closed || t.hidden)" @click="choose(t.id,t.title)">
            <span>{{ t.title }}<small v-if="t.id===1 && t.title!==$t('主话题')"> · {{ $t('主话题') }}</small></span>
            <small v-if="t.hidden || t.closed">{{ $t(t.hidden?'已隐藏':'已关闭') }}</small><small v-if="t.id">#{{t.id}}</small>
          </button>
          <button v-if="manual>0 && !visible.length" type="button" @click="choose(manual)">{{ $t('使用话题 ID') }} #{{manual}}</button>
          <p v-if="!loading && !visible.length && !manual && !error" class="forum-group">{{ $t('当前列表没有匹配项，可点击搜索') }}</p>
        </div>
        <footer><span role="status" v-if="loading">{{ $t('加载中…') }}</span>
          <button v-else-if="next && query.trim()===pageQuery" type="button" class="text-action" @click="load(true)">{{ $t('加载更多') }}</button>
          <button type="button" class="text-action" :disabled="loading" @click="query='';load(false,true)">{{ $t('刷新') }}</button>
        </footer>
      </dialog>
    </div>`
  };
  window.TgcsTopics = {TopicField, parseLink};
})();
