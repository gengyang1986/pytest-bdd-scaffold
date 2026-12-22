import os

import pytest
from pytest_bdd import scenarios, given, when, then

import support.auth as auth

scenarios("../features/api_manager_login_success.feature")


@pytest.fixture
def ctx():
    return {}


@given("使用 manager 角色的登录凭据")
def _(ctx):
    assert os.getenv("API_BASE_URL"), "缺少环境变量 API_BASE_URL"
    credentials = auth.credentials("manager")
    assert credentials, "缺少环境变量 LOGIN_USERNAME / LOGIN_PASSWORD（manager 角色）"
    ctx["credentials"] = credentials


@when("使用该凭据获取 manager 角色的认证请求头")
def _(ctx):
    headers = auth.headers("manager")
    assert headers, "manager 角色登录失败，未获取到认证请求头"
    ctx["headers"] = dict(headers)


@then("manager 认证请求头中包含授权相关字段")
def _(ctx):
    headers = {str(key).lower(): value for key, value in ctx["headers"].items()}
    auth_keys = [
        key for key in headers if "auth" in key or "token" in key or key == "cookie"
    ]
    assert auth_keys, "认证请求头中缺少授权字段，实际字段: %s" % sorted(headers.keys())
