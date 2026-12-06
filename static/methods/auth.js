// 辅助账号登录、验证码及切换账号的请求流程。
(() => {
  const api = window.TgcsApi;
  const translateMessage = (text) => window.TgcsI18n ? window.TgcsI18n.translateMessage(text) : text;
  const authMethods = {
    async sendUserCode(phoneNumber) {
      if (this.sendCodeCooldown > 0 || this.authSubmitting) return;
      const normalizedPhone = String(phoneNumber || "").trim();
      if (!normalizedPhone) {
        this.showAppError("发送验证码失败：手机号不能为空");
        return;
      }
      const previousCooldown = this.sendCodeCooldown || 0;
      this.userAuth = {
        ...this.userAuth,
        status: "awaiting_code",
        awaiting_code: true,
        phone_number: normalizedPhone,
      };
      this.updateUserAuthLabel();
      this.sendCodeCooldown = Math.max(previousCooldown, 30);
      this.authSubmitting = true;
      try {
        const res = api.ensureSuccess(await api.postJson("/api/user_auth/send_code", { phone_number: normalizedPhone }), "发送验证码失败");
        this.showToast(res.message || "已发送请求");
        if (res.send_code_cooldown) {
          this.sendCodeCooldown = Math.max(this.sendCodeCooldown, Number(res.send_code_cooldown) || 0);
        }
        await this.loadUserAuthStatus();
        await this.fetchAppInfo();
      } catch (exc) {
        this.sendCodeCooldown = previousCooldown;
        this.handleApiError(exc, "发送验证码失败");
        try {
          await this.loadUserAuthStatus();
          await this.fetchAppInfo();
        } catch (_) {}
      } finally {
        this.authSubmitting = false;
      }
    },
    async verifyUserCode(phoneCode) {
      this.authSubmitting = true;
      try {
        const res = api.ensureSuccess(await api.postJson("/api/user_auth/sign_in", { phone_code: phoneCode }), "登录失败");
        this.showToast(res.message || "验证码已提交");
        await this.loadUserAuthStatus();
        await this.fetchAppInfo();
      } catch (error) {
        this.handleApiError(error, "登录失败");
      } finally {
        this.authSubmitting = false;
      }
    },
    async submitUserPassword(password) {
      this.authSubmitting = true;
      try {
        const res = api.ensureSuccess(await api.postJson("/api/user_auth/check_password", { password }), "登录失败");
        this.showToast(res.message || "密码已提交");
        await this.loadUserAuthStatus();
        await this.fetchAppInfo();
      } catch (error) {
        this.handleApiError(error, "登录失败");
      } finally {
        this.authSubmitting = false;
      }
    },
    async cancelUserAuth() {
      this.authSubmitting = true;
      try {
        const res = api.ensureSuccess(await api.postJson("/api/user_auth/cancel", {}), "取消登录失败");
        this.showToast(res.message || "已取消登录");
        await this.loadUserAuthStatus();
        await this.fetchAppInfo();
      } catch (error) {
        this.handleApiError(error, "取消登录失败");
      } finally {
        this.authSubmitting = false;
      }
    },
    async switchUserAccount() {
      if (!window.confirm(translateMessage("要切换 Telegram 账号吗？\n当前账号会退出登录，你需要重新登录另一个账号。"))) return;
      this.authSubmitting = true;
      try {
        const res = api.ensureSuccess(await api.postJson("/api/user_auth/switch_account", {}), "切换账号失败");
        this.showToast(res.message || "已切换账号");
        await this.loadUserAuthStatus();
        await this.fetchAppInfo();
      } catch (error) {
        this.handleApiError(error, "切换账号失败");
      } finally {
        this.authSubmitting = false;
      }
    },
  };

  (window.TgcsMethodGroups ||= {}).authMethods = authMethods;
})();
