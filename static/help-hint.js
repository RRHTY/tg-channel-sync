// 就近展示辅助说明；浮层不参与卡片布局，点击可固定，键盘和触屏也能使用。
(() => {
  let hintSequence = 0;
  window.TgcsHelpHint = {
    props: ["text", "label", "descriptionId"],
    data() {
      return { opened: false, pinned: false, hideTimer: null, placement: "below", position: {}, hintId: "tgcs-help-" + (++hintSequence) };
    },
    computed: {
      popupId() { return this.descriptionId || this.hintId; },
    },
    watch: {
      opened(value) { this.listen(value); },
    },
    beforeUnmount() { clearTimeout(this.hideTimer); this.listen(false); },
    methods: {
      contains(target) { return this.$el.contains(target) || this.$refs.popup.contains(target); },
      show() {
        clearTimeout(this.hideTimer);
        this.opened = true;
        this.$nextTick(() => this.reposition());
      },
      enter(event) { if (event.pointerType !== "touch") this.show(); },
      leave() {
        // 给指针留出从图标移入浮层的时间；固定或键盘聚焦时保持展开。
        clearTimeout(this.hideTimer);
        this.hideTimer = setTimeout(() => {
          if (!this.pinned && !this.contains(document.activeElement)) this.close();
        }, 120);
      },
      toggle() {
        if (this.pinned) this.close();
        else { this.pinned = true; this.show(); }
      },
      close() { clearTimeout(this.hideTimer); this.opened = false; this.pinned = false; },
      focusOut(event) { if (!this.contains(event.relatedTarget)) this.close(); },
      outside(event) { if (!this.contains(event.target)) this.close(); },
      triggerTab(event) {
        const link = this.$refs.popup.querySelector('a[href]');
        if (!event.shiftKey && this.opened && link) {
          event.preventDefault();
          link.focus({ preventScroll: true });
        }
      },
      popupTab(event) {
        // Teleport 不改变卡片布局；离开帮助链接后回到图标附近的正常 Tab 顺序。
        this.$refs.trigger.focus({ preventScroll: true });
        if (event.shiftKey) event.preventDefault();
        else this.close();
      },
      keydown(event) {
        if (event.key !== "Escape") return;
        if (this.$refs.popup.contains(document.activeElement)) this.$refs.trigger.focus({ preventScroll: true });
        this.close();
      },
      listen(active) {
        const method = active ? "addEventListener" : "removeEventListener";
        document[method]("pointerdown", this.outside);
        document[method]("keydown", this.keydown);
        window[method]("resize", this.reposition);
        window[method]("scroll", this.reposition, true);
      },
      reposition() {
        const anchor = this.$refs.trigger.getBoundingClientRect();
        const popup = this.$refs.popup.getBoundingClientRect();
        const edge = 12;
        const above = anchor.bottom + popup.height > window.innerHeight - edge && anchor.top >= popup.height + edge;
        this.placement = above ? "above" : "below";
        this.position = {
          left: Math.max(edge, Math.min(anchor.left, document.documentElement.clientWidth - popup.width - edge)) + "px",
          top: (above ? anchor.top - popup.height : anchor.bottom) + "px",
        };
      },
    },
    template: `<span class="help-hint" @pointerenter="enter" @pointerleave="leave" @focusout="focusOut">
      <button ref="trigger" type="button" class="help-trigger"
        :aria-label="$t('查看说明：{label}', {label: $t(label)})" :aria-expanded="opened" :aria-controls="popupId" :aria-describedby="opened ? popupId : undefined"
        @focus="show" @click.stop.prevent="toggle" @keydown.tab="triggerTab">
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="10" cy="10" r="7.25"/><path d="M10 9v5M10 6.1v.2" stroke-linecap="round"/></svg>
      </button>
      <teleport to="body">
        <span v-show="opened" ref="popup" :id="popupId" role="note" class="help-popup" :class="'help-popup-' + placement" :style="position"
          @pointerenter="enter" @pointerleave="leave" @focusin="show" @focusout="focusOut" @keydown.tab="popupTab">
          <span class="help-bubble"><slot>{{ $t(text) }}</slot></span>
        </span>
      </teleport>
    </span>`,
  };
})();
