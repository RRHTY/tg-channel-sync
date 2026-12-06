// 系统/消息日志切换与阅读位置；日志行由共享 LogPanel 渲染。
(() => {
  const { LogPanel } = window.TgcsUi;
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

  Object.assign(window.TgcsComponents ||= {}, { LogViewer });
})();
