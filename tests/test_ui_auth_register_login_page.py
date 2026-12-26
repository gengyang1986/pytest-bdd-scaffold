"""页面注册与登录 BDD 步骤（pytest-bdd + Playwright 页面用例）。

页面契约来源（源仓 backend_web / webapp）：
  webapp/src/views/AuthView.vue     /auth 认证页：登录/注册模式切换、表单校验、提交流程
  webapp/src/router/index.js        未登录访问受保护路由重定向 /auth；已登录访问 /auth 重定向 /
  webapp/src/services/axios.js      登录 401 → 「用户名或密码错误」；令牌写入 localStorage（satoken / token_expires）

环境变量（由「环境管理」提供，代码内不写默认地址/账号/密码）：
  BASE_URL   前端页面地址（Web/UI 用例专用），由模板 base_url / page fixture 读取
测试数据：注册与登录场景使用随机唯一账号（qa_ui_<随机后缀>）真实注册，用例可重复执行，
          不依赖环境中已存在的账号，也不在 feature/代码中写入真实密码。
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from pages.auth_page import AuthPage

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "ui_auth_register_login_page.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

TIMEOUT_MS = 15000
HOME_PATHS = ("", "/")
TOGGLE_LINKS = ("立即注册", "立即登录")


# ==================== fixtures ====================

@pytest.fixture
def ctx() -> dict:
    """场景内共享数据（每个场景一份）。"""
    return {}


@pytest.fixture
def auth_page(page) -> AuthPage:
    """认证页 Page Object：page / BASE_URL 均来自模板 fixture 与环境变量。"""
    page.set_default_timeout(TIMEOUT_MS)
    return AuthPage(page)


# ==================== 公共工具 ====================

def _new_account() -> dict:
    """随机唯一账号：真实注册一个新用户，保证用例可重复执行。"""
    suffix = uuid.uuid4().hex[:12]
    return {
        "username": f"qa_ui_{suffix}",
        "email": f"qa_ui_{suffix}@example.com",
        "password": f"Uiqa{suffix}9",
    }


def _switch_to_register_mode(auth_page: AuthPage) -> None:
    auth_page.click_register_tab()
    expect(auth_page.heading).to_have_text("创建账号")
    expect(auth_page.field("邮箱")).to_be_visible()


def _fill_register_form(auth_page: AuthPage, username: str, email: str, password: str, confirm: str) -> None:
    auth_page.fill("用户名", username)
    auth_page.fill("邮箱", email)
    auth_page.fill("密码", password)
    auth_page.fill("确认密码", confirm)


def _register_account(auth_page: AuthPage, account: dict) -> None:
    """通过页面真实注册新账号，并等待约 0.5s 后自动切回登录模式。"""
    _switch_to_register_mode(auth_page)
    _fill_register_form(auth_page, account["username"], account["email"], account["password"], account["password"])
    auth_page.submit()
    expect(auth_page.success_toast.first).to_be_visible(timeout=TIMEOUT_MS)
    expect(auth_page.heading).to_have_text("欢迎回来", timeout=TIMEOUT_MS)


def _submit_login(auth_page: AuthPage, username: str, password: str) -> None:
    auth_page.fill("用户名", username)
    auth_page.fill("密码", password)
    auth_page.submit()


def _wait_for_path(page, predicate: Callable[[str], bool], desc: str, timeout_ms: int = TIMEOUT_MS) -> str:
    deadline = time.time() + timeout_ms / 1000
    path = ""
    while time.time() < deadline:
        path = urlparse(page.url).path
        if predicate(path):
            return path
        page.wait_for_timeout(200)
    raise AssertionError(f"等待页面跳转到 {desc} 超时，当前路径为 {path!r}（完整地址：{page.url}）")


# ==================== Given ====================

@given("我打开登录注册页面并清空本地登录态")
def _given_open_auth_page(auth_page: AuthPage, base_url: str) -> None:
    auth_page.open(base_url)
    auth_page.clear_local_storage()
    auth_page.reload()
    expect(auth_page.submit_button).to_be_visible()


@given("我已用随机新账号提交注册并注册成功")
def _given_registered_account(auth_page: AuthPage, ctx: dict) -> None:
    account = _new_account()
    ctx["account"] = account
    _register_account(auth_page, account)


@given("我已用随机新账号完成注册并登录进入首页")
def _given_logged_in_account(auth_page: AuthPage, ctx: dict) -> None:
    account = _new_account()
    ctx["account"] = account
    _register_account(auth_page, account)
    _submit_login(auth_page, account["username"], account["password"])
    _wait_for_path(auth_page.page, lambda p: p in HOME_PATHS, "首页 /")


# ==================== When ====================

@when('我点击 "{tab}" 标签')
def _when_click_mode_tab(auth_page: AuthPage, tab: str) -> None:
    if tab == "登录":
        auth_page.click_login_tab()
    elif tab == "注册":
        auth_page.click_register_tab()
    else:
        raise AssertionError(f"未知的认证模式标签：{tab!r}（可选：登录 / 注册）")


@when('我点击 "{link}" 链接')
def _when_click_toggle_link(auth_page: AuthPage, link: str) -> None:
    assert link in TOGGLE_LINKS, f"未知的认证模式切换链接：{link!r}（可选：{list(TOGGLE_LINKS)}）"
    auth_page.click_toggle_mode_link()


@when('我在 "{field}" 输入框输入 "{value}"')
def _when_fill_field(auth_page: AuthPage, field: str, value: str) -> None:
    auth_page.fill(field, value)


@when("我点击提交按钮")
def _when_submit(auth_page: AuthPage) -> None:
    auth_page.submit()


@when("我用随机新账号提交注册且两次密码一致")
def _when_register_random_account(auth_page: AuthPage, ctx: dict) -> None:
    account = _new_account()
    ctx["account"] = account
    _switch_to_register_mode(auth_page)
    _fill_register_form(auth_page, account["username"], account["email"], account["password"], account["password"])
    auth_page.submit()


@when("我用相同用户名与新的邮箱再次提交注册")
def _when_register_existing_username(auth_page: AuthPage, ctx: dict) -> None:
    account = ctx["account"]
    new_email = f"qa_ui_dup_{uuid.uuid4().hex[:10]}@example.com"
    _switch_to_register_mode(auth_page)
    _fill_register_form(auth_page, account["username"], new_email, account["password"], account["password"])
    auth_page.submit()


@when("我用刚注册的账号与正确密码提交登录")
def _when_login_with_registered_account(auth_page: AuthPage, ctx: dict) -> None:
    account = ctx["account"]
    _submit_login(auth_page, account["username"], account["password"])


@when("我用刚注册的账号与错误密码提交登录")
def _when_login_with_wrong_password(auth_page: AuthPage, ctx: dict) -> None:
    account = ctx["account"]
    _submit_login(auth_page, account["username"], f"Wrong-{account['password']}")


@when("我点击密码可见性切换图标")
def _when_toggle_password_visibility(auth_page: AuthPage) -> None:
    auth_page.toggle_password_visibility()


@when(parsers.parse("我将浏览器视口设置为 {width:d}x{height:d}"))
def _when_set_viewport(auth_page: AuthPage, width: int, height: int) -> None:
    auth_page.set_viewport(width, height)


@when("我访问登录页")
def _when_visit_auth_page(auth_page: AuthPage, base_url: str) -> None:
    # 已登录时访问 /auth 会被路由守卫重定向到首页，因此这里只导航、不等待登录表单出现
    auth_page.goto(base_url)


@when("我访问首页")
def _when_visit_home(auth_page: AuthPage, base_url: str) -> None:
    auth_page.goto(base_url, "/")


# ==================== Then ====================

@then('认证页标题应显示 "{text}"')
def _then_heading(auth_page: AuthPage, text: str) -> None:
    expect(auth_page.heading).to_have_text(text)


@then('"{field}" 输入框应可见')
def _then_field_visible(auth_page: AuthPage, field: str) -> None:
    expect(auth_page.field(field)).to_be_visible()


@then('"{field}" 输入框应不可见')
def _then_field_hidden(auth_page: AuthPage, field: str) -> None:
    expect(auth_page.field(field)).to_be_hidden()


@then('"{field}" 输入框的值为空')
def _then_field_empty(auth_page: AuthPage, field: str) -> None:
    expect(auth_page.field(field)).to_have_value("")


@then('"{field}" 输入框类型应为 "{input_type}"')
def _then_field_type(auth_page: AuthPage, field: str, input_type: str) -> None:
    actual = auth_page.input_type(field)
    assert actual == input_type, f"「{field}」输入框 type 应为 {input_type!r}，实际 {actual!r}"


@then("登录标签应处于激活状态")
def _then_login_tab_active(auth_page: AuthPage) -> None:
    expect(auth_page.login_tab).to_have_attribute("aria-selected", "true")


@then('提交按钮文本应为 "{text}"')
def _then_submit_text(auth_page: AuthPage, text: str) -> None:
    expect(auth_page.submit_button).to_have_text(text)


@then("提交按钮应可见")
def _then_submit_visible(auth_page: AuthPage) -> None:
    expect(auth_page.submit_button).to_be_visible()


@then('页面应显示校验错误 "{text}"')
def _then_validation_error(auth_page: AuthPage, text: str) -> None:
    expect(auth_page.validation_error(text)).to_be_visible()


@then("页面应不显示任何校验错误")
def _then_no_validation_error(auth_page: AuthPage) -> None:
    expect(auth_page.validation_errors).to_have_count(0)


@then('页面应弹出成功提示 "{summary}"')
def _then_success_toast(auth_page: AuthPage, summary: str) -> None:
    toast = auth_page.success_toast.first
    expect(toast).to_be_visible(timeout=TIMEOUT_MS)
    expect(toast.locator(".p-toast-summary")).to_have_text(summary)


@then('页面应弹出失败提示 "{summary}"')
def _then_error_toast(auth_page: AuthPage, summary: str) -> None:
    toast = auth_page.error_toast.first
    expect(toast).to_be_visible(timeout=TIMEOUT_MS)
    expect(toast.locator(".p-toast-summary")).to_have_text(summary)


@then('页面应弹出失败提示详情 "{detail}"')
def _then_error_toast_detail(auth_page: AuthPage, detail: str) -> None:
    expect(auth_page.error_toast.first.locator(".p-toast-detail")).to_have_text(detail, timeout=TIMEOUT_MS)


@then("页面应跳转到首页")
def _then_on_home(auth_page: AuthPage) -> None:
    _wait_for_path(auth_page.page, lambda p: p in HOME_PATHS, "首页 /")


@then("页面应停留在登录页")
def _then_stay_on_auth_page(auth_page: AuthPage) -> None:
    _wait_for_path(auth_page.page, lambda p: p.rstrip("/").endswith("/auth"), "登录页 /auth")


@then('页面应显示 "{text}" 链接')
def _then_toggle_link_text(auth_page: AuthPage, text: str) -> None:
    expect(auth_page.toggle_mode_link).to_contain_text(text)


@then("浏览器本地应保存有效的访问令牌")
def _then_token_saved(auth_page: AuthPage) -> None:
    token = auth_page.local_storage("satoken")
    assert token and len(token) > 8, f"登录后未在 localStorage 写入 satoken：{token!r}"
    expires = auth_page.local_storage("token_expires") or "0"
    assert int(float(expires)) > int(time.time()), (
        f"localStorage.token_expires 应为未来的秒级时间戳，实际 {expires!r}"
    )


@then('登录页底部应展示备案号 "{text}" 并链接到 "{href}"')
def _then_icp_link(auth_page: AuthPage, text: str, href: str) -> None:
    link = auth_page.icp_link
    expect(link).to_be_visible()
    expect(link).to_have_text(text)
    expect(link).to_have_attribute("href", href)