import os

from pytest_bdd import scenarios, given, when, then

scenarios("../features/api_env_config_check.feature")


@given("测试环境变量已加载", target_fixture="env")
def _( ):
    return os.environ


@when("读取接口基础地址配置", target_fixture="api_base_url")
def _(env):
    return env.get("API_BASE_URL")


@then("应能获取到非空的 API_BASE_URL")
def _(api_base_url):
    assert api_base_url, "缺少环境变量 API_BASE_URL"
