"""认证页（/auth）Page Object：登录 / 注册模式切换、表单填写与状态读取。

页面契约来源（源仓 backend_web / webapp）：
  webapp/src/views/AuthView.vue
    - data-testid：auth-login-tab / auth-register-tab / auth-toggle-mode / auth-form /
      auth-username / auth-email / auth-password / auth-confirm-password / auth-submit / auth-icp
    - PrimeVue InputText 的 data-testid 落在 <input> 自身；
      PrimeVue Password 的 data-testid 落在包装元素上，需要再向下定位内部 <input>
    - 标题 h2：「欢迎回来」（登录模式）/「创建账号」（注册模式）
    - 表单校验错误：表单内 .text-red-500 段落
    - toast：.p-toast-message-success / .p-toast-message-error（.p-toast-summary / .p-toast-detail）

页面对象只暴露业务动作与可读状态，不读取环境变量、不硬编码账号/密码；断言留在 step 中。
"""
from __future__ import annotations

from playwright.sync_api import Locator, Page

AUTH_PATH = "/auth"

# UI 名称 -> data-testid
INPUT_TESTID = {
    "用户名": "auth-username",
    "邮箱": "auth-email",
    "密码": "auth-password",
    "确认密码": "auth-confirm-password",
}
# PrimeVue Password 组件的 testid 在包装元素上，需要再定位内部 input
PASSWORD_FIELDS = ("密码", "确认密码")


class AuthPage:
    def __init__(self, page: Page):
        self.page = page
        self.heading = page.locator("h2").first
        self.form = page.get_by_test_id("auth-form")
        self.login_tab = page.get_by_test_id("auth-login-tab")
        self.register_tab = page.get_by_test_id("auth-register-tab")
        self.toggle_mode_link = page.get_by_test_id("auth-toggle-mode")
        self.submit_button = page.get_by_test_id("auth-submit")
        self.icp_link = page.get_by_test_id("auth-icp")
        self.validation_errors = self.form.locator(".text-red-500")
        self.success_toast = page.locator(".p-toast-message-success")
        self.error_toast = page.locator(".p-toast-message-error")

    # ---------- 导航 ----------

    def goto(self, base_url: str, path: str = AUTH_PATH) -> None:
        self.page.goto(f"{base_url.rstrip('/')}{path}", wait_until="domcontentloaded")

    def open(self, base_url: str) -> None:
        """打开认证页并等待登录表单可交互。"""
        self.goto(base_url, AUTH_PATH)
        self.submit_button.wait_for(state="visible")

    def clear_local_storage(self) -> None:
        self.page.evaluate("() => window.localStorage.clear()")

    def reload(self) -> None:
        self.page.reload(wait_until="domcontentloaded")
        self.submit_button.wait_for(state="visible")

    def local_storage(self, key: str) -> str | None:
        return self.page.evaluate("(key) => window.localStorage.getItem(key)", key)

    def set_viewport(self, width: int, height: int) -> None:
        self.page.set_viewport_size({"width": width, "height": height})

    # ---------- 模式切换（登录 / 注册） ----------

    def click_login_tab(self) -> None:
        self.login_tab.click()

    def click_register_tab(self) -> None:
        self.register_tab.click()

    def click_toggle_mode_link(self) -> None:
        self.toggle_mode_link.click()

    # ---------- 表单 ----------

    def field(self, name: str) -> Locator:
        if name not in INPUT_TESTID:
            raise AssertionError(f"未知的认证页输入框：{name!r}（可选：{list(INPUT_TESTID)}）")
        test_id = INPUT_TESTID[name]
        if name in PASSWORD_FIELDS:
            return self.page.get_by_test_id(test_id).locator("input")
        return self.page.get_by_test_id(test_id)

    def fill(self, name: str, value: str) -> None:
        self.field(name).fill(value)

    def input_type(self, name: str) -> str:
        return self.field(name).get_attribute("type") or ""

    def submit(self) -> None:
        self.submit_button.click()

    # ---------- 密码可见性 ----------

    def toggle_password_visibility(self) -> None:
        wrapper = self.page.get_by_test_id("auth-password")
        for selector in (".p-password-toggle-mask-icon", "i.pi-eye", "i.pi-eye-slash", "svg"):
            candidate = wrapper.locator(selector)
            if candidate.count():
                candidate.first.click()
                return
        raise AssertionError("密码输入框内未找到显示/隐藏切换图标（.p-password-toggle-mask-icon / svg）")

    # ---------- 状态读取 ----------

    def validation_error(self, text: str) -> Locator:
        return self.validation_errors.filter(has_text=text).first

    def validation_error_texts(self) -> list[str]:
        return [t.strip() for t in self.validation_errors.all_inner_texts()]

    def success_toast_summary(self) -> Locator:
        return self.success_toast.first.locator(".p-toast-summary")

    def error_toast_summary(self) -> Locator:
        return self.error_toast.first.locator(".p-toast-summary")

    def error_toast_detail(self) -> Locator:
        return self.error_toast.first.locator(".p-toast-detail")