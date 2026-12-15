"""注册 / 登录页面 BDD 步骤（pytest-bdd + Playwright sync API）。

页面来源（源仓 webapp）：src/views/AuthView.vue、src/router/index.js
定位约定与源仓 webapp/e2e/steps/authSteps.js 保持一致：
  用户名/邮箱   data-testid=auth-username / auth-email（PrimeVue InputText，testid 落在 input 上）
  密码/确认密码  data-testid 落在 PrimeVue Password 的包装元素上，需再定位内部 input
  提交按钮      data-testid=auth-submit；模式切换 auth-login-tab / auth-register-tab
  toast        .p-toast-message-success / .p-toast-message-error

执行前需：pip install -r requirements.txt && playwright install chromium
"""
import os
import re
import time
import uuid

import pytest
from playwright.sync_api import expect, sync_playwright
from pytest_bdd import given, scenarios, then, when

from utils.env import EnvironmentNotConfigured, ui_base_url

scenarios("../features/ui_auth_register_login.feature")

DEFAULT_TIMEOUT_MS = 15000


def _password_input(page, testid: str):
    """PrimeVue Password 的 testid 在外层包装元素上，内部才是真正的 input。"""
    return page.get_by_test_id(testid).locator("input")


def _new_account():
    """随机测试账号：每次真实注册一个新账号，保证用例可重复执行。"""
    suffix = uuid.uuid4().hex[:12]
    return {
        "username": f"qa_ui_{suffix}",
        "email": f"qa_ui_{suffix}@example.com",
        "password": f"Uiqa{suffix}9!",
    }


@pytest.fixture(scope="session")
def playwright_browser():
    try:
        ui_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=os.getenv("PW_HEADLESS", "1") != "0")
        except Exception as exc:  # 浏览器未安装/启动失败
            pytest.skip(f"Chromium 启动失败，请先执行 `playwright install chromium`：{exc}")
        yield browser
        browser.close()


@pytest.fixture
def ui_page(playwright_browser):
    context = playwright_browser.new_context(
        base_url=ui_base_url(),
        viewport={"width": 1440, "height": 900},
    )
    page = context.new_page()
    page.set_default_timeout(DEFAULT_TIMEOUT_MS)
    yield page
    context.close()


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


# ==================== Given ====================

@given("我打开登录注册页并清空本地登录态")
def _open_auth_page(ui_page):
    ui_page.goto("/auth")
    ui_page.evaluate("() => window.localStorage.clear()")
    ui_page.reload()
    expect(ui_page.get_by_test_id("auth-submit")).to_be_visible()


# ==================== When ====================

@when("我切换到注册模式并提交随机新账号的注册信息")
def _register_random_account(ui_page, ctx):
    account = _new_account()
    ui_page.get_by_test_id("auth-register-tab").click()
    expect(ui_page.locator("h2").first).to_have_text("创建账号")
    ui_page.get_by_test_id("auth-username").fill(account["username"])
    ui_page.get_by_test_id("auth-email").fill(account["email"])
    _password_input(ui_page, "auth-password").fill(account["password"])
    _password_input(ui_page, "auth-confirm-password").fill(account["password"])
    ui_page.get_by_test_id("auth-submit").click()
    ctx["account"] = account


@when("我用刚注册的账号登录")
def _login_with_new_account(ui_page, ctx):
    account = ctx["account"]
    ui_page.get_by_test_id("auth-username").fill(account["username"])
    _password_input(ui_page, "auth-password").fill(account["password"])
    ui_page.get_by_test_id("auth-submit").click()


@when("我用刚注册的账号和错误密码登录")
def _login_with_wrong_password(ui_page, ctx):
    account = ctx["account"]
    ui_page.get_by_test_id("auth-username").fill(account["username"])
    _password_input(ui_page, "auth-password").fill("Wrong-" + account["password"])
    ui_page.get_by_test_id("auth-submit").click()


@when("我切换到注册模式")
def _switch_to_register_mode(ui_page):
    ui_page.get_by_test_id("auth-register-tab").click()


@when("我切换到注册模式并输入两次不一致的密码")
def _switch_to_register_with_mismatched_password(ui_page):
    ui_page.get_by_test_id("auth-register-tab").click()
    ui_page.get_by_test_id("auth-username").fill(f"qa_mismatch_{uuid.uuid4().hex[:8]}")
    ui_page.get_by_test_id("auth-email").fill(f"qa_mismatch_{uuid.uuid4().hex[:8]}@example.com")
    _password_input(ui_page, "auth-password").fill("Test123456")
    _password_input(ui_page, "auth-confirm-password").fill("Different654321")
    ui_page.get_by_test_id("auth-submit").click()


@when("我访问首页")
def _goto_home(ui_page):
    ui_page.goto("/")


# ==================== Then ====================

@then('页面应提示 "{summary}"')
def _then_success_toast(ui_page, summary):
    toast = ui_page.locator(".p-toast-message-success").first
    expect(toast).to_be_visible()
    expect(toast.locator(".p-toast-summary")).to_have_text(summary)


@then('页面应提示错误 "{detail}"')
def _then_error_toast(ui_page, detail):
    toast = ui_page.locator(".p-toast-message-error").first
    expect(toast).to_be_visible()
    expect(toast.locator(".p-toast-detail")).to_have_text(detail)


@then('页面标题应显示 "{text}"')
def _then_heading(ui_page, text):
    expect(ui_page.locator("h2").first).to_have_text(text)


@then("页面应显示邮箱输入框")
def _then_email_visible(ui_page):
    expect(ui_page.get_by_test_id("auth-email")).to_be_visible()


@then("页面应显示确认密码输入框")
def _then_confirm_password_visible(ui_page):
    expect(ui_page.get_by_test_id("auth-confirm-password")).to_be_visible()


@then("页面应跳转到首页")
def _then_home_page(ui_page):
    expect(ui_page).not_to_have_url(re.compile(r"/auth"))
    expect(ui_page).to_have_url(re.compile(r"/$"))


@then("页面应停留在登录页")
def _then_stay_on_auth_page(ui_page):
    expect(ui_page).to_have_url(re.compile(r"/auth"))


@then("浏览器本地应保存有效的访问令牌")
def _then_token_saved(ui_page):
    token = ui_page.evaluate("() => window.localStorage.getItem('satoken')")
    assert token and len(token) > 8, f"登录后未写入 satoken：{token!r}"
    expires = ui_page.evaluate("() => Number(window.localStorage.getItem('token_expires') || 0)")
    assert expires > int(time.time()), f"token_expires 不是未来时间：{expires}"


@then('页面应显示校验错误 "{text}"')
def _then_validation_error(ui_page, text):
    expect(ui_page.locator(".text-red-500", has_text=text).first).to_be_visible()
