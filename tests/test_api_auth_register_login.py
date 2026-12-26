"""认证接口：注册 / 登录 / 当前用户信息（pytest-bdd + requests + 最小 protobuf 编解码）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/AuthController.java
  src/main/java/com/lambdatest/app/config/ApiLoginFilter.java
  proto/auth.proto

注意：认证接口的请求体与响应体都是 application/x-protobuf（不是 JSON），
本文件用 utils/protobuf_min.py 做 wire-format 编解码，不依赖 protoc 生成物。
接口地址只来自 API_BASE_URL（见 utils/env.py#api_base_url），不在代码里写默认地址与账号。
"""
from __future__ import annotations

import time
import uuid

import pytest
import requests
from pytest_bdd import given, parsers, scenarios, then, when

from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

scenarios("../features/api_auth_register_login.feature")

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
REGISTER_OK_MESSAGE = "注册成功"
# 契约上 POST /api/auth/register 成功返回 200（AuthController 使用 ResponseEntity.ok）。
# 前置步骤只放宽到 200/201，成功码本身由「新账号注册成功」场景单独断言。
REGISTER_SUCCESS_STATUS = (200, 201)


class AuthApi:
    """认证接口最小客户端：请求体与响应体均为 protobuf 二进制。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": PROTOBUF_CONTENT_TYPE,
            "Accept": PROTOBUF_CONTENT_TYPE,
        })

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def register(self, username: str, email: str, password: str) -> requests.Response:
        """RegisterRequest{1:username, 2:email, 3:password}"""
        payload = pb.encode_message({1: username, 2: email, 3: password})
        return self.session.post(self._url("/auth/register"), data=payload, timeout=30)

    def login(self, username: str, password: str) -> requests.Response:
        """LoginRequest{1:username, 2:password}"""
        payload = pb.encode_message({1: username, 2: password})
        return self.session.post(self._url("/auth/login"), data=payload, timeout=30)

    def current_user(self, token: str | None = None) -> requests.Response:
        """GET /api/auth/current，令牌放 satoken 请求头。"""
        headers = {"satoken": token} if token else {}
        return self.session.get(self._url("/auth/current"), headers=headers, timeout=30)


def _preview(raw: bytes, limit: int = 200) -> str:
    """响应体预览，便于断言失败时定位（不打印任何令牌/密码明文）。"""
    return raw[:limit].decode("utf-8", errors="replace")


def _parse_message(raw: bytes) -> str:
    """MessageResponse{message=1}；非 protobuf 响应体（例如过滤器返回的 JSON 错误）返回空串。"""
    if not raw:
        return ""
    try:
        return pb.parse_message_response(raw)
    except Exception:
        return ""


def _parse_auth_response(raw: bytes):
    """AuthResponse{tokens=1, user=2}；解析失败返回 None。"""
    if not raw:
        return None
    try:
        return pb.parse_auth_response(raw)
    except Exception:
        return None


@pytest.fixture(scope="session")
def api():
    try:
        base_url = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    return AuthApi(base_url)


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


def _new_account() -> dict:
    """随机测试账号：保证用例可重复执行，不依赖环境中已有的账号。"""
    suffix = uuid.uuid4().hex[:12]
    return {
        "username": f"qa_api_{suffix}",
        "email": f"qa_api_{suffix}@example.com",
        "password": f"Apiqa{suffix}9!",
    }


def _record_register(ctx, resp: requests.Response) -> None:
    ctx["response"] = {
        "status": resp.status_code,
        "raw": resp.content,
        "message": _parse_message(resp.content),
    }


def _record_login(ctx, resp: requests.Response) -> None:
    ctx["response"] = {
        "status": resp.status_code,
        "raw": resp.content,
        "parsed": _parse_auth_response(resp.content) if resp.status_code == 200 else None,
    }


# ==================== Given ====================

@given("我已通过接口注册了一个随机账号")
def _given_registered_account(api, ctx):
    account = _new_account()
    resp = api.register(**account)
    message = _parse_message(resp.content)
    assert resp.status_code in REGISTER_SUCCESS_STATUS, (
        f"前置注册失败：status={resp.status_code} body={_preview(resp.content)!r}"
    )
    assert message == REGISTER_OK_MESSAGE, (
        f"前置注册提示异常：message={message!r} body={_preview(resp.content)!r}"
    )
    ctx["account"] = account


# ==================== When ====================

@when("我用随机账号通过接口注册")
def _when_register_random(api, ctx):
    account = _new_account()
    resp = api.register(**account)
    ctx["account"] = account
    _record_register(ctx, resp)


@when("我用同一用户名再次注册")
def _when_register_same_username(api, ctx):
    account = ctx["account"]
    other = _new_account()
    resp = api.register(account["username"], other["email"], account["password"])
    _record_register(ctx, resp)


@when("我用同一邮箱但不同用户名注册")
def _when_register_same_email(api, ctx):
    account = ctx["account"]
    other = _new_account()
    resp = api.register(other["username"], account["email"], account["password"])
    _record_register(ctx, resp)


@when("我用该账号和正确密码登录")
def _when_login_with_correct_password(api, ctx):
    account = ctx["account"]
    resp = api.login(account["username"], account["password"])
    _record_login(ctx, resp)


@when("我用该账号和错误密码登录")
def _when_login_with_wrong_password(api, ctx):
    account = ctx["account"]
    resp = api.login(account["username"], "Wrong-" + account["password"])
    _record_login(ctx, resp)


@when("我用不存在的账号和某个密码登录")
def _when_login_with_unknown_user(api, ctx):
    username = f"no_such_user_{uuid.uuid4().hex[:10]}"
    resp = api.login(username, "Whatever123456")
    _record_login(ctx, resp)


@when("我不带令牌请求当前用户信息")
def _when_current_without_token(api, ctx):
    resp = api.current_user()
    ctx["response"] = {"status": resp.status_code, "raw": resp.content}


# ==================== Then ====================

@then(parsers.parse("接口响应状态码为 {expected:d}"))
def _then_status_code(ctx, expected):
    response = ctx["response"]
    assert response["status"] == expected, (
        f"期望状态码 {expected}，实际 {response['status']}；"
        f"响应体预览：{_preview(response.get('raw') or b'')!r}"
    )


@then(parsers.parse('响应提示为 "{expected}"'))
def _then_message(ctx, expected):
    actual = ctx["response"].get("message")
    assert actual == expected, (
        f"期望提示 {expected!r}，实际 {actual!r}；"
        f"响应体预览：{_preview(ctx['response'].get('raw') or b'')!r}"
    )


@then("登录响应应包含有效的访问令牌与刷新令牌")
def _then_valid_tokens(ctx):
    parsed = ctx["response"].get("parsed")
    assert parsed, (
        "登录响应体为空或不是 AuthResponse，无法解析令牌；"
        f"响应体预览：{_preview(ctx['response'].get('raw') or b'')!r}"
    )
    tokens = parsed["tokens"]
    assert tokens["access_token"], f"access_token 为空：{tokens}"
    assert tokens["refresh_token"], f"refresh_token 为空：{tokens}"
    assert tokens["access_token"] != tokens["refresh_token"], (
        f"access_token 与 refresh_token 不应相同：{tokens}"
    )
    now = int(time.time())
    assert tokens["access_token_expires_at"] > now, (
        f"access_token_expires_at 应为未来时间：{tokens}，当前时间={now}"
    )
    assert tokens["refresh_token_expires_at"] > now, (
        f"refresh_token_expires_at 应为未来时间：{tokens}，当前时间={now}"
    )


@then("登录响应中的用户名与邮箱应与注册信息一致")
def _then_user_info_matches(ctx):
    account = ctx["account"]
    parsed = ctx["response"].get("parsed")
    assert parsed, "登录响应体无法解析为 AuthResponse"
    user = parsed["user"]
    assert user["id"] > 0, f"登录响应用户 id 非法：{user}"
    assert user["username"] == account["username"], f"用户名不一致：{user} vs {account['username']}"
    assert user["email"] == account["email"], f"邮箱不一致：{user} vs {account['email']}"
    assert isinstance(user["roles"], list), f"roles 应为列表：{user}"


@then("使用返回的访问令牌可以获取当前用户信息")
def _then_current_user(api, ctx):
    parsed = ctx["response"].get("parsed")
    assert parsed, "登录响应体无法解析为 AuthResponse，取不到 access_token"
    token = parsed["tokens"]["access_token"]
    resp = api.current_user(token)
    assert resp.status_code == 200, (
        f"GET /api/auth/current 期望 200，实际 {resp.status_code}；"
        f"携带 satoken 请求头仍被拒绝，响应体预览：{_preview(resp.content)!r}"
    )
    info = pb.parse_user_info(resp.content)
    account = ctx["account"]
    assert info["username"] == account["username"], f"当前用户与登录用户不一致：{info} vs {account['username']}"
    assert info["email"] == account["email"], f"当前用户邮箱与注册邮箱不一致：{info} vs {account['email']}"


@then("登录响应体为空")
def _then_empty_body(ctx):
    raw = ctx["response"].get("raw")
    assert raw == b"", f"期望空响应体，实际 {raw!r}（预览：{_preview(raw or b'')!r}）"