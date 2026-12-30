import os
from pytest_bdd import scenarios, given, then

scenarios("../features/unauth_redirect_to_login.feature")


@given("未登录状态打开首页")
def open_home(page):
    base_url = os.getenv("BASE_URL")
    assert base_url, "缺少环境变量 BASE_URL"
    page.goto(f"{base_url.rstrip('/')}/", wait_until="domcontentloaded")


@then("页面应跳转到登录页")
def assert_redirected_to_login(page):
    page.wait_for_url("**/login**", timeout=10000)
    assert "/login" in page.url, f"当前地址 {page.url} 未跳转到登录页"
