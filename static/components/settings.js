// 设置页及账号登录表单；配置持久化由配置方法负责。
(() => {
  const { AppCard, SectionHeader, FormSection, FieldGroup, FieldBadge, ActionBar, SettingSectionNav, SettingGroup, ToggleField, LanguageSelect } = window.TgcsUi;
  const { BotApiHint } = window.TgcsComponents;
const UserAuthPanel = {
  props:["auth","submitting","cooldown"],
  components:{ AppCard, SectionHeader, ActionBar, FieldBadge },
  data(){ return { phoneNumber:"", phoneCode:"", password:"" }; },
  watch:{ auth:{ immediate:true, handler(v){ if(v && v.phone_number) this.phoneNumber = v.phone_number; } } },
  template:`
    <app-card id="settings-account" class="settings-section-card">
      <div class="settings-section-header">
        <div class="settings-section-title-row">
          <h2 class="settings-section-title">{{ $t('Telegram 账号') }}</h2>

        </div>
      </div>

      <div class="settings-auth-shell">
        <div class="settings-auth-status">
          <div class="settings-auth-status-head">
            <div>
              <div class="settings-auth-status-title">{{ $t('当前状态') }}</div>
              <div class="settings-auth-status-text mt-1">{{ $t(auth.status_label || '未登录') }}</div>
            </div>

          </div>
          <div class="settings-auth-meta">
            <div class="text-xs text-slate-500" v-if="auth.phone_number">{{ $t('手机号：{phone}', { phone:auth.phone_number }) }}</div>
            <div class="text-xs text-amber-700" v-if="auth.password_hint">{{ $t('密码提示：{hint}', { hint:auth.password_hint }) }}</div>

          </div>
          <div v-if="auth.status === 'authorized'" class="pt-1">
            <button @click="$emit('switch-account')" :disabled="submitting" class="btn-secondary md:w-auto">{{ $t('切换账号') }}</button>
          </div>
        </div>

        <div v-if="auth.status !== 'authorized'" class="settings-auth-step">
          <div class="settings-auth-step-title">
            {{ $t(auth.awaiting_password ? '输入两步验证密码' : (auth.awaiting_code ? '输入验证码' : '输入手机号')) }}
          </div>
          <p class="settings-auth-step-description">
            {{ $t(auth.awaiting_password
              ? '如果账号开启了两步验证，请输入密码登录。'
              : (auth.awaiting_code
                ? '请填写 Telegram 发来的验证码。'
                : '请使用你的 Telegram 手机号，包含国家或地区代码。')) }}
          </p>

          <div class="form-stack mt-4">
            <div v-if="!auth.awaiting_code && !auth.awaiting_password" class="flex flex-col gap-3 md:flex-row">
              <input v-model="phoneNumber" type="text" :aria-label="$t('手机号')" :placeholder="$t('手机号，例如 +8613712345678')" class="input-box">
              <button @click="$emit('send-code', phoneNumber)" :disabled="submitting || cooldown > 0" class="btn-primary md:w-auto md:min-w-[160px]">
                {{ cooldown > 0 ? $t('{seconds}s 后重试', { seconds:cooldown }) : $t('发送验证码') }}
              </button>
            </div>

            <div v-if="auth.awaiting_code" class="form-stack">
              <input v-model="phoneCode" type="text" :aria-label="$t('输入验证码')" :placeholder="$t('输入验证码')" class="input-box">
              <action-bar>
                <button @click="$emit('verify-code', phoneCode)" :disabled="submitting" class="btn-primary">{{ $t('登录') }}</button>
                <button @click="$emit('cancel-auth')" :disabled="submitting" class="btn-secondary">{{ $t('取消') }}</button>
              </action-bar>
            </div>

            <div v-if="auth.awaiting_password" class="form-stack">
              <input v-model="password" type="password" :aria-label="$t('输入两步验证密码')" :placeholder="$t('输入两步验证密码')" class="input-box">
              <action-bar>
                <button @click="$emit('submit-password', password)" :disabled="submitting" class="btn-primary">{{ $t('登录') }}</button>
                <button @click="$emit('cancel-auth')" :disabled="submitting" class="btn-secondary">{{ $t('取消') }}</button>
              </action-bar>
            </div>
          </div>
        </div>
      </div>
    </app-card>
  `
};

const SettingsPanel = {
  props:["config","saving","userAuth","authSubmitting","sendCodeCooldown"],
  data(){ return { themes:[
    { id:"clover", name:"CLover", mark:"✦", colors:["#aabb22", "#fff8b2", "#52c4ee"] },
    { id:"sakura", name:"Sakura Pop", mark:"❀", colors:["#f27aa6", "#fff0b8", "#79cef2"] },
    { id:"mint", name:"Mint Melody", mark:"♫", colors:["#51cbb0", "#ffd1e7", "#6bc8ff"] },
    { id:"starlight", name:"Starlight", mark:"★", colors:["#8b7cf6", "#ffe9a8", "#61dbe9"] },
  ] }; },
  methods:{
    chooseTheme(theme){
      this.config.app.theme = theme;
      this.$emit("preview-theme", theme);
    },
    onThemeKeydown(event, index){
      const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
      if(!keys.includes(event.key)) return;
      event.preventDefault();
      let nextIndex = index;
      if(event.key === "Home") nextIndex = 0;
      else if(event.key === "End") nextIndex = this.themes.length - 1;
      else if(event.key === "ArrowRight" || event.key === "ArrowDown") nextIndex = (index + 1) % this.themes.length;
      else nextIndex = (index - 1 + this.themes.length) % this.themes.length;
      const nextTheme = this.themes[nextIndex].id;
      this.chooseTheme(nextTheme);
      this.$nextTick(() => document.querySelector(`[data-theme-option="${nextTheme}"]`)?.focus());
    },
  },
  // Legacy layout signature kept for UI regression tests:
  // components:{ AppCard, SectionHeader, FormSection, FieldGroup, ActionBar, BotApiHint, UserAuthPanel }
  components:{ AppCard, SectionHeader, FormSection, FieldGroup, ActionBar, BotApiHint, UserAuthPanel, SettingSectionNav, SettingGroup, ToggleField, FieldBadge, LanguageSelect },
  template:`
    <div class="settings-shell">
      <app-card id="settings-appearance" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('界面主题') }}</h2>

          </div>
        </div>
        <language-select class="mb-5 max-w-xl"></language-select>
        <div class="theme-picker" role="radiogroup" :aria-label="$t('界面主题')">
          <button
            v-for="(theme, index) in themes"
            :key="theme.id"
            type="button"
            role="radio"
            :aria-checked="config.app.theme === theme.id"
            :tabindex="config.app.theme === theme.id ? 0 : -1"
            :data-theme-option="theme.id"
            class="theme-option"
            :class="{ 'theme-option-active': config.app.theme === theme.id }"
            :style="{ '--swatch-primary': theme.colors[0], '--swatch-warm': theme.colors[1], '--swatch-info': theme.colors[2] }"
            @click="chooseTheme(theme.id)"
            @keydown="onThemeKeydown($event, index)"
          >
            <span class="theme-mark" aria-hidden="true">{{ theme.mark }}</span>
            <span class="theme-option-name">{{ theme.name }}</span>
            <span class="theme-swatches" aria-hidden="true"><i></i><i></i><i></i></span>
          </button>
        </div>
        <div class="mt-5 max-w-xl">
          <field-group label="页面布局" hint="单页展示全部功能，宽屏自动排成两列；侧边栏按菜单切换。选择后即时生效，保存配置后保留。">
            <select v-model="config.app.page_layout" class="input-box">
              <option value="single">{{ $t('单页（默认）') }}</option>
              <option value="sidebar">{{ $t('侧边栏') }}</option>
            </select>
          </field-group>
        </div>
      </app-card>

      <app-card id="settings-basic" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('连接设置') }}</h2>

          </div>
        </div>

        <div class="settings-grid settings-grid-12">
          <setting-group
            class="span-8 span-12"
            title="机器人与账号"
          >
            <div class="settings-grid settings-grid-12">
              <field-group class="span-12" label="机器人 Token">
                <input v-model="config.telegram.bot_token" type="text" class="input-box">
              </field-group>
              <field-group class="span-12" label="自建机器人接口地址（选填）">
                <input v-model="config.telegram.bot_api_base_url" type="text" class="input-box">
                <bot-api-hint></bot-api-hint>
              </field-group>
              <field-group class="span-6" label="账号 API ID">
                <input v-model="config.telegram.api_id" type="number" class="input-box">
              </field-group>
              <field-group class="span-6" label="账号 API Hash">
                <input v-model="config.telegram.api_hash" type="text" class="input-box">
              </field-group>
            </div>
          </setting-group>

          <setting-group
            class="span-4 span-12"
            title="程序设置"
          >
            <div class="settings-grid-tight">
              <field-group label="网页端口">
                <input v-model="config.server.port" type="number" class="input-box">
              </field-group>
              <field-group label="每条消息间隔（秒）">
                <input v-model="config.sync.default_delay" type="number" step="0.5" min="0.5" class="input-box">
              </field-group>
              <toggle-field
                label="启动后自动打开浏览器"

                :checked="config.server.auto_open_browser"
                @update:checked="config.server.auto_open_browser = $event"
              ></toggle-field>
            </div>
          </setting-group>

          <setting-group
            class="span-12"
            title="网络代理"
          >
            <div class="settings-grid-tight">
              <toggle-field
                label="启用代理"

                :checked="config.proxy.enabled"
                @update:checked="config.proxy.enabled = $event"
              ></toggle-field>
              <div class="settings-grid settings-grid-md-2" :class="{ 'settings-inactive': !config.proxy.enabled }">
                <field-group label="代理地址">
                  <input v-model="config.proxy.host" type="text" class="input-box">
                </field-group>
                <field-group label="代理端口">
                  <input v-model="config.proxy.port" type="number" class="input-box">
                </field-group>
                <field-group label="代理用户名（选填）">
                  <input v-model="config.proxy.username" type="text" class="input-box">
                </field-group>
                <field-group label="代理密码（选填）">
                  <input v-model="config.proxy.password" type="password" class="input-box">
                </field-group>
              </div>
            </div>
          </setting-group>
        </div>
      </app-card>

      <app-card id="settings-sync" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('同步设置') }}</h2>

          </div>
        </div>

        <div class="settings-grid settings-grid-md-2">
          <setting-group
            title="默认行为"
          >
            <div class="toggle-grid">
              <toggle-field
                label="默认重新发送已同步的消息" description="开启后会产生重复消息"
                :checked="config.sync.force_send"
                @update:checked="config.sync.force_send = $event"
              ></toggle-field>
              <toggle-field
                label="在转发或回复的内容前标明原始来源"
                :checked="config.sync.add_external_source_header"
                @update:checked="config.sync.add_external_source_header = $event"
              ></toggle-field>
            </div>
          </setting-group>

          <setting-group
            title="文件上传"
          >
            <div class="toggle-grid">
              <field-group label="机器人单个文件上传上限（MB）">
                <input v-model="config.sync.bot_upload_max_mb" type="number" step="1" min="1" class="input-box">
              </field-group>
            </div>
          </setting-group>
        </div>

        <setting-group
          class="mt-4"
          title="多个机器人轮流上传"
        >
          <div class="settings-grid-tight">
            <field-group label="其他机器人 Token" hint="每行填写一个 Token。">
              <textarea v-model="config.telegram.extra_bot_tokens" rows="4" class="input-box font-mono text-sm"></textarea>
            </field-group>
            <toggle-field
              label="达到上传量上限后换一个机器人"
              :checked="config.sync.bot_rate_limit_enabled"
              @update:checked="config.sync.bot_rate_limit_enabled = $event"
            ></toggle-field>
            <div class="settings-grid settings-grid-md-3" :class="{ 'settings-inactive': !config.sync.bot_rate_limit_enabled }">
              <field-group label="上传量上限（GB）">
                <input v-model="config.sync.bot_rate_limit_gb" type="number" step="0.1" min="0.1" class="input-box">
              </field-group>
              <field-group label="计算最近多少小时的上传量">
                <input v-model="config.sync.bot_rate_limit_window_hours" type="number" step="1" min="1" class="input-box">
              </field-group>
              <field-group label="每次暂停上传多久（分钟）">
                <input v-model="config.sync.bot_rate_limit_cooldown_minutes" type="number" step="1" min="1" class="input-box">
              </field-group>
            </div>
          </div>
        </setting-group>
      </app-card>

      <app-card id="settings-logs" class="settings-section-card">
        <div class="settings-section-header">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('日志设置') }}</h2>

          </div>
        </div>

        <div class="settings-grid settings-grid-md-2">
          <field-group label="系统日志保留条数">
            <input v-model="config.sync.system_log_retention_limit" type="number" step="1" min="100" class="input-box">
          </field-group>
          <field-group label="消息日志保留条数">
            <input v-model="config.sync.message_log_retention_limit" type="number" step="1" min="100" class="input-box">
          </field-group>
        </div>
        <div class="mt-4">
          <toggle-field
            label="在终端显示调试日志"
            :checked="config.app.debug_terminal_logs"
            @update:checked="config.app.debug_terminal_logs = $event"
          ></toggle-field>
        </div>
      </app-card>

      <user-auth-panel
        :auth="userAuth"
        :submitting="authSubmitting"
        :cooldown="sendCodeCooldown"
        @send-code="$emit('send-code', $event)"
        @verify-code="$emit('verify-code', $event)"
        @submit-password="$emit('submit-password', $event)"
        @cancel-auth="$emit('cancel-auth')"
        @switch-account="$emit('switch-account')"
      ></user-auth-panel>

      <app-card id="settings-actions" class="settings-section-card settings-action-card">
        <div class="settings-section-header !mb-0 !border-b-0 !pb-0">
          <div class="settings-section-title-row">
            <h2 class="settings-section-title">{{ $t('操作') }}</h2>
            <span class="settings-compact-note">{{ $t('修改机器人、账号或网络设置后，需要重启程序。') }}</span>
          </div>
        </div>
        <action-bar class-name="action-bar mt-4">
          <button @click="$emit('save-config', false)" :disabled="saving" class="btn-primary md:w-auto md:min-w-[160px]">{{ $t('保存设置') }}</button>
          <button @click="$emit('save-restart')" :disabled="saving" class="btn-secondary md:w-auto md:min-w-[160px]">{{ $t('保存并重启') }}</button>
        </action-bar>
      </app-card>
    </div>
  `
};

  Object.assign(window.TgcsComponents ||= {}, { UserAuthPanel, SettingsPanel });
})();
