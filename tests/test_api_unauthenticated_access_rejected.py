import os

import pytest
from pytest_bdd import scenarios, given, when, then

from api.client import ApiClient

scenarios("../features/api_unauthenticated_access_rejected.feature")


@pytest.fixture
def ctx():
    return {}


@given("准备一个未携带认证信息的接口客户端")
def _(ctx):
    assert os.getenv("API_BASE_URL"), "缺少环境变量 API_BASE_URL"
    ctx["client"] = ApiClient()


@when("未认证访问受保护的项目列表接口")
def _(ctx):
    ctx["response"] = ctx["client"].get("/api/projects")


@then("接口返回未授权状态码")
def _(ctx):
    response = ctx["response"]
    assert response.status_code in (401, 403), (
        "未认证访问受保护接口应返回 401 或 403，实际返回 %s" % response.status_code
    )
