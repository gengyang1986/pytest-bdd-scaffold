"""模型供应商管理与 LLM 调用用量汇总 BDD 步骤（pytest-bdd + requests）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/ModelProviderController.java
    POST   /api/model-providers                      新增（仅 sysadmin）→ 201，名称/BaseURL 必填，slug 唯一
    GET    /api/model-providers/{id}                 详情（登录即可），apiKey 只回脱敏形式
    POST   /api/model-providers/{id}/invoke          启用：向第一个模型发消息 → 200 {reply, modelId, activated:true}
    POST   /api/model-providers/{id}/deactivate      停用（仅 sysadmin）→ 200 {activated:false}
    DELETE /api/model-providers/{id}                 软删除（仅 sysadmin）→ 204
  src/main/java/com/lambdatest/app/controller/LlmUsageController.java
    GET /api/llm-usage/summary?from&to               仅 sysadmin，默认近 30 天
  src/main/java/com/lambdatest/app/service/LlmUsageService.java
    返回 {from, to, users[{userId,userLabel,calls,promptTokens,completionTokens,totalTokens}],
          totals{calls,promptTokens,completionTokens,totalTokens}}
  src/main/java/com/lambdatest/app/controller/AuthController.java
    POST /api/auth/login 为 application/x-protobuf（LoginRequest{1:username,2:password}），
    访问令牌通过 sa-token 的 satoken 请求头携带。

安全约定：baseUrl / 账号 / 密钥 / 上游模型全部来自「环境管理」的环境变量，
用例自身只生成随机的供应商名称与 slug，不写死任何凭据。
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env
from utils import protobuf_min as pb

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "model_provider_and_llm_usage.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROVIDER_API = "/model-providers"
USAGE_API = "/llm-usage/summary"
LOGIN_API = "/auth/login"
TOKEN_HEADER = env.get("SA_TOKEN_HEADER", "satoken") or "satoken"
MASK_MARK = "****"
TOTAL_KEYS = ("calls", "promptTokens", "completionTokens", "totalTokens")


# ==================== 环境与客户端 ====================

def _api_base_url() -> str:
    """后端接口根地址：优先 API_BASE_URL；否则回落到 UI_BASE_URL（或 BASE_URL）+ /api。"""
    api = env.get("API_BASE_URL")
    if api:
        api = api.rstrip("/")
        return api if api.endswith("/api") else api + "/api"
    ui = env.get("UI_BASE_URL") or env.get("BASE_URL")
    if not ui:
        raise RuntimeError(
            "缺少环境变量 API_BASE_URL（或 UI_BASE_URL/BASE_URL）：请在「环境管理」中配置后端接口根地址"
        )
    return ui.rstrip("/") + "/api"


@pytest.fixture(scope="session")
def http():
    try:
        return ApiClient(base_url=_api_base_url())
    except RuntimeError as exc:  # 环境未配置 → 跳过而不是报错
        pytest.skip(str(exc))


@pytest.fixture
def ctx(http):
    """场景级上下文；场景结束后软删除本场景创建的供应商（失败也不影响结论）。"""
    state = {"created_providers": []}
    try:
        yield state
    finally:
        token = state.get("token")
        if token:
            for provider_id in state["created_providers"]:
                try:
                    http.delete(f"{PROVIDER_API}/{provider_id}", headers=_auth_headers(token))
                except Exception:  # 清理失败不掩盖用例结果
                    pass


def _auth_headers(token: str, json_body: bool = False) -> dict:
    headers = {TOKEN_HEADER: token}
    if json_body:
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "application/json"
    return headers


def _login(http: ApiClient, username: str, password: str) -> str:
    resp = http.post(
        LOGIN_API,
        data=pb.encode_message({1: username, 2: password}),
        headers={"Content-Type": "application/x-protobuf", "Accept": "application/x-protobuf"},
    )
    assert resp.status_code == 200, f"管理员登录失败：status={resp.status_code}"
    parsed = pb.parse_auth_response(resp.content)
    token = parsed["tokens"]["access_token"]
    assert token, "管理员登录响应中没有 access_token"
    return token


def _record(ctx, resp):
    """记录响应；创建/查询成功时登记 providerId 以便清理。"""
    try:
        body = resp.json()
    except ValueError:
        body = None
    ctx["response"] = {"status": resp.status_code, "body": body, "text": resp.text}
    if isinstance(body, dict) and body.get("id") and resp.status_code in (200, 201):
        if body["id"] not in ctx["created_providers"]:
            ctx["created_providers"].append(body["id"])
    return body


def _provider_base_url() -> str:
    """供应商接入地址：优先环境变量，缺省用 RFC 2606 保留域占位（不可路由，避免误请求）。"""
    return env.get("LLM_PROVIDER_BASE_URL") or "https://llm-provider.example.invalid/v1"


def _fake_api_key(suffix: str) -> str:
    """仅用于落库/脱敏校验的假密钥（不是真实凭据）。"""
    return f"sk-qa-{suffix}-{suffix[::-1]}"


# ==================== Given ====================

@given("我以系统管理员身份登录接口")
def _given_sysadmin_login(http, ctx):
    username = env.get("SYSADMIN_USERNAME") or env.get("API_USERNAME")
    password = env.get("SYSADMIN_PASSWORD") or env.get("API_PASSWORD")
    if not username or not password:
        pytest.skip(
            "缺少环境变量 SYSADMIN_USERNAME / SYSADMIN_PASSWORD（或 API_USERNAME / API_PASSWORD）："
            "请在「环境管理」中配置系统管理员账号"
        )
    ctx["token"] = _login(http, username, password)


@given("我已存在一个配置了模型与密钥的可用模型供应商")
def _given_usable_provider(http, ctx):
    base_url = env.get("LLM_PROVIDER_BASE_URL")
    api_key = env.get("LLM_PROVIDER_API_KEY")
    model_id = env.get("LLM_PROVIDER_MODEL_ID") or env.get("LLM_PROVIDER_MODEL")
    if not (base_url and api_key and model_id):
        pytest.skip(
            "启用场景需要真实上游：请配置 LLM_PROVIDER_BASE_URL / LLM_PROVIDER_API_KEY / LLM_PROVIDER_MODEL_ID"
        )
    suffix = uuid.uuid4().hex[:8]
    payload = {
        "name": f"QA 启用供应商 {suffix}",
        "slug": f"qa-enable-{suffix}",
        "apiFormat": "openai",
        "baseUrl": base_url,
        "apiKey": api_key,
        "models": json.dumps([{"modelId": model_id, "displayName": model_id}], ensure_ascii=False),
        "allowCodeRead": False,
    }
    resp = http.post(PROVIDER_API, json=payload, headers=_auth_headers(ctx["token"], json_body=True))
    body = _record(ctx, resp)
    assert resp.status_code == 201, f"前置创建供应商失败：status={resp.status_code} body={body}"
    assert body and body.get("id"), f"前置创建供应商未返回 id：{body}"
    ctx["provider_id"] = body["id"]
    ctx["provider_payload"] = payload


# ==================== When ====================

@when("我新增一个模型供应商，配置名称、接入地址、密钥与是否允许读取代码")
def _when_create_provider(http, ctx):
    suffix = uuid.uuid4().hex[:8]
    payload = {
        "name": f"QA 模型供应商 {suffix}",
        "slug": f"qa-provider-{suffix}",
        "apiFormat": "openai",
        "baseUrl": _provider_base_url(),
        "apiKey": _fake_api_key(suffix),
        "models": json.dumps([{"modelId": f"qa-model-{suffix}", "displayName": f"QA 模型 {suffix}"}],
                             ensure_ascii=False),
        "allowCodeRead": True,
    }
    ctx["provider_payload"] = payload
    resp = http.post(PROVIDER_API, json=payload, headers=_auth_headers(ctx["token"], json_body=True))
    body = _record(ctx, resp)
    if body and body.get("id"):
        ctx["provider_id"] = body["id"]


@when("我启用该模型供应商")
def _when_activate_provider(http, ctx):
    resp = http.post(f"{PROVIDER_API}/{ctx['provider_id']}/invoke", headers=_auth_headers(ctx["token"]))
    _record(ctx, resp)


@when("我停用该模型供应商")
def _when_deactivate_provider(http, ctx):
    resp = http.post(f"{PROVIDER_API}/{ctx['provider_id']}/deactivate", headers=_auth_headers(ctx["token"]))
    _record(ctx, resp)


@when("我查询最近 30 天的 LLM 调用用量汇总")
def _when_query_llm_usage(http, ctx):
    # 不传 from/to，验证默认「近 30 天」区间
    resp = http.get(USAGE_API, headers=_auth_headers(ctx["token"]))
    _record(ctx, resp)


# ==================== Then ====================

@then(parsers.parse("接口响应状态码为 {expected:d}"))
def _then_status_code(ctx, expected):
    response = ctx["response"]
    assert response["status"] == expected, (
        f"期望状态码 {expected}，实际 {response['status']}；响应体：{response['body'] or response['text']}"
    )


@then("返回的供应商名称与接入地址应与提交内容一致")
def _then_provider_echo(ctx):
    body = ctx["response"]["body"] or {}
    payload = ctx["provider_payload"]
    assert body.get("name") == payload["name"], f"名称不一致：{body.get('name')!r} vs {payload['name']!r}"
    assert body.get("baseUrl") == payload["baseUrl"], (
        f"接入地址不一致：{body.get('baseUrl')!r} vs {payload['baseUrl']!r}"
    )
    assert body.get("slug") == payload["slug"], f"标识不一致：{body.get('slug')!r} vs {payload['slug']!r}"


@then("返回的密钥应脱敏且不包含明文密钥")
def _then_api_key_masked(ctx):
    body = ctx["response"]["body"] or {}
    masked = body.get("apiKey") or ""
    plain = ctx["provider_payload"]["apiKey"]
    assert MASK_MARK in masked, f"密钥未脱敏：{masked!r}"
    assert plain not in masked, "响应中出现了明文密钥"
    assert body.get("hasApiKey") is True, f"hasApiKey 应为 true：{body}"
    assert "apiKeyEncrypted" not in body, "响应中不应出现密文字段"


@then("返回的「允许读取代码」标记应为已允许")
def _then_allow_code_read_true(ctx):
    body = ctx["response"]["body"] or {}
    assert body.get("allowCodeRead") is True, f"allowCodeRead 应为 true：{body.get('allowCodeRead')!r}"


@then("再次查询该供应商仍保留允许读取代码与脱敏密钥配置")
def _then_detail_keeps_config(http, ctx):
    provider_id = ctx["provider_id"]
    resp = http.get(f"{PROVIDER_API}/{provider_id}", headers=_auth_headers(ctx["token"]))
    body = _record(ctx, resp)
    assert resp.status_code == 200, f"查询供应商详情失败：status={resp.status_code} body={body}"
    assert body.get("allowCodeRead") is True, f"详情中 allowCodeRead 丢失：{body.get('allowCodeRead')!r}"
    assert body.get("hasApiKey") is True, f"详情中 hasApiKey 应为 true：{body}"
    assert MASK_MARK in (body.get("apiKey") or ""), f"详情中密钥未脱敏：{body.get('apiKey')!r}"
    assert ctx["provider_payload"]["apiKey"] not in (body.get("apiKey") or ""), "详情中出现明文密钥"


@then("该供应商应处于启用状态并返回模型回复")
def _then_provider_activated(ctx):
    body = ctx["response"]["body"] or {}
    assert body.get("activated") is True, f"启用后 activated 应为 true：{body}"
    assert body.get("modelId"), f"启用响应缺少 modelId：{body}"
    assert (body.get("reply") or "").strip(), f"启用成功后未返回模型回复：{body}"


@then("停用后该供应商应处于停用状态")
def _then_provider_deactivated(ctx):
    body = ctx["response"]["body"] or {}
    assert body.get("activated") is False, f"停用后 activated 应为 false：{body.get('activated')!r}"


@then("汇总应包含时间范围、按用户明细与总量统计")
def _then_usage_shape(ctx):
    body = ctx["response"]["body"] or {}
    assert body.get("from"), f"汇总缺少起始时间 from：{body}"
    assert body.get("to"), f"汇总缺少结束时间 to：{body}"
    assert isinstance(body.get("users"), list), f"users 应为数组：{body.get('users')!r}"
    totals = body.get("totals")
    assert isinstance(totals, dict), f"totals 应为对象：{totals!r}"
    for key in TOTAL_KEYS:
        assert key in totals, f"totals 缺少字段 {key}：{totals}"
    for row in body["users"]:
        assert row.get("userId") is not None, f"用户明细缺少 userId：{row}"
        for key in TOTAL_KEYS:
            assert key in row, f"用户明细缺少字段 {key}：{row}"


@then("汇总总量应等于各用户用量之和")
def _then_usage_totals_match(ctx):
    body = ctx["response"]["body"]
    rows = body["users"]
    totals = body["totals"]
    for key in TOTAL_KEYS:
        expected = sum(int(row.get(key) or 0) for row in rows)
        actual = int(totals.get(key) or 0)
        assert actual == expected, f"totals.{key} 与明细求和不一致：{actual} != {expected}"


@then("汇总中的调用次数与 token 数应为非负整数")
def _then_usage_values_non_negative(ctx):
    body = ctx["response"]["body"]
    for key in TOTAL_KEYS:
        value = int(body["totals"].get(key) or 0)
        assert isinstance(value, int) and value >= 0, f"totals.{key} 应为非负整数：{value!r}"
        for row in body["users"]:
            row_value = int(row.get(key) or 0)
            assert row_value >= 0, f"用户 {row.get('userId')} 的 {key} 为负：{row_value!r}"