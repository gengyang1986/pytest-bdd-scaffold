"""用户认证 BDD 步骤：注册 / 登录 / 刷新令牌 / 多设备登出 / 修改密码。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/AuthController.java
  src/main/java/com/lambdatest/app/service/PasswordService.java
  src/main/java/com/lambdatest/app/service/RefreshTokenService.java
  openapi/auth.yaml

要点：
  - /auth/register、/auth/login、/auth/refresh、/auth/logout、/auth/current 请求与响应都是
    application/x-protobuf（裸 protobuf 二进制），复用 utils/protobuf_min.py 编解码；
  - /auth/change-password 是 application/json，失败体为 SaResult{code,msg}，
    成功体为 {"message": "密码修改成功"}；
  - 地址只从环境变量读取（API_BASE_URL，缺省回落到 UI_BASE_URL/BASE_URL + /api）；
    账号全部场景内随机生成，不写死 URL、账号与 token。
"""
from __future__ import annotations

import time
import uuid

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support.env import get
from utils import protobuf_min as pb

scenarios("../features/user_authentication.feature")

PROTOBUF = "application/x-protobuf"
TOKEN_HEADER = "satoken"
REGISTER_OK = "注册成功"


# ==================== 环境与客户端 ====================

def _api_base_url() -> str:
    """接口根地址（含 /api 前缀），只从环境变量取，不写默认地址。"""
    raw = get("API_BASE_URL")
    if not raw:
        ui = get("UI_BASE_URL") or get("BASE_URL")
        if not ui:
            raise RuntimeError(
                "缺少 API_BASE_URL（或 UI_BASE_URL / BASE_URL）：请在环境管理或执行环境中配置"
            )
        raw = ui.rstrip("/") + "/api"
    raw = raw.rstrip("/")
    return raw if raw.endswith("/api") else raw + "/api"


@pytest.fixture(scope="session")
def auth_api_base() -> str:
    try:
        return _api_base_url()
    except RuntimeError as exc:
        pytest.skip(str(exc))


@pytest.fixture
def auth_ctx() -> dict:
    """场景内共享数据（每个场景一份）。"""
    return {}


def _json_message(resp) -> str:
    """统一取提示文本：注册/登录类是 MessageResponse，改密失败是 SaResult{msg}。"""
    try:
        payload = resp.json()
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    return payload.get("msg") or payload.get("message") or ""


class Device:
    """一台设备的认证客户端：独立 session + 独立 satoken，用于验证多设备会话隔离。"""

    def __init__(self, base_url: str):
        self.client = ApiClient(base_url=base_url)
        self.client.session.headers.update({"Content-Type": PROTOBUF, "Accept": PROTOBUF})

    def register(self, account: dict) -> dict:
        """POST /auth/register：RegisterRequest{1:username, 2:email, 3:password}。"""
        body = pb.encode_message(
            {1: account["username"], 2: account["email"], 3: account["password"]}
        )
        resp = self.client.post("/auth/register", data=body)
        message = pb.parse_message_response(resp.content) if resp.content else ""
        return {"status": resp.status_code, "message": message}

    def login(self, username: str, password: str) -> dict:
        """POST /auth/login：LoginRequest{1:username, 2:password} -> AuthResponse。"""
        body = pb.encode_message({1: username, 2: password})
        resp = self.client.post("/auth/login", data=body)
        parsed = None
        if resp.status_code == 200 and resp.content:
            parsed = pb.parse_auth_response(resp.content)
        return {"status": resp.status_code, "parsed": parsed, "raw": resp.content}

    def refresh(self, refresh_token: str) -> dict:
        """POST /auth/refresh：RefreshTokenRequest{1:refresh_token} -> TokenPair。"""
        body = pb.encode_message({1: refresh_token})
        resp = self.client.post("/auth/refresh", data=body)
        tokens = None
        if resp.status_code == 200 and resp.content:
            tokens = pb.parse_token_pair(resp.content)
        return {"status": resp.status_code, "tokens": tokens, "raw": resp.content}

    def logout(self, access_token: str) -> dict:
        """POST /auth/logout：只作废当前设备（按当前 access token 定位）。"""
        resp = self.client.post("/auth/logout", headers={TOKEN_HEADER: access_token})
        message = pb.parse_message_response(resp.content) if resp.content else ""
        return {"status": resp.status_code, "message": message}

    def current(self, access_token: str) -> tuple:
        """GET /auth/current -> UserInfo{id, username, email, projects, roles}。"""
        resp = self.client.get("/auth/current", headers={TOKEN_HEADER: access_token})
        info = None
        if resp.status_code == 200 and resp.content:
            info = pb.parse_user_info(resp.content)
        return resp.status_code, info

    def change_password(self, access_token: str, old_password: str, new_password: str) -> dict:
        """POST /auth/change-password（JSON），必须带登录态。"""
        resp = self.client.post(
            "/auth/change-password",
            json={"oldPassword": old_password, "newPassword": new_password},
            headers={TOKEN_HEADER: access_token, "Content-Type": "application/json"},
        )
        return {"status": resp.status_code, "message": _json_message(resp)}


def _new_account() -> dict:
    """随机测试账号：保证用例可重复执行，不依赖环境里已有的账号。"""
    suffix = uuid.uuid4().hex[:12]
    return {
        "username": f"qa_auth_{suffix}",
        "email": f"qa_auth_{suffix}@example.com",
        "password": f"Authqa{suffix}9!",
    }


def _new_password() -> str:
    return f"Newpass{uuid.uuid4().hex[:10]}9!"


def _register_ok(device: Device, account: dict) -> None:
    result = device.register(account)
    # 源码方法上声明 @ResponseStatus(CREATED)，但成功分支显式返回 ResponseEntity.ok()，
    # 因此实际可能是 200 也可能是 201，这里按 2xx 成功语义断言。
    assert result["status"] in (200, 201), f"前置注册失败：{result}"
    assert result["message"] == REGISTER_OK, f"前置注册提示异常：{result['message']!r}"


def _login_ok(device: Device, account: dict) -> dict:
    result = device.login(account["username"], account["password"])
    assert result["status"] == 200 and result["parsed"], f"前置登录失败：status={result['status']}"
    return result["parsed"]


# ==================== Given ====================

@given("我准备了一套未注册的随机账号")
def _given_random_account(auth_ctx):
    auth_ctx["account"] = _new_account()


@given("我已用随机账号注册成功")
def _given_registered_account(auth_ctx, auth_api_base):
    account = _new_account()
    device = Device(auth_api_base)
    _register_ok(device, account)
    auth_ctx["account"] = account
    auth_ctx["device"] = device


@given("我已用随机账号注册并完成登录")
def _given_registered_and_logged_in(auth_ctx, auth_api_base):
    account = _new_account()
    device = Device(auth_api_base)
    _register_ok(device, account)
    auth_ctx["account"] = account
    auth_ctx["device"] = device
    auth_ctx["login"] = _login_ok(device, account)
    auth_ctx["new_password"] = _new_password()


@given("我已在设备A与设备B上用同一随机账号分别登录")
def _given_two_devices(auth_ctx, auth_api_base):
    account = _new_account()
    device_a = Device(auth_api_base)
    device_b = Device(auth_api_base)
    _register_ok(device_a, account)
    parsed_a = _login_ok(device_a, account)
    parsed_b = _login_ok(device_b, account)
    auth_ctx["account"] = account
    auth_ctx["device_a"] = {"device": device_a, "tokens": parsed_a["tokens"]}
    auth_ctx["device_b"] = {"device": device_b, "tokens": parsed_b["tokens"]}


# ==================== When ====================

@when("我用该账号信息调用注册接口")
def _when_register(auth_ctx, auth_api_base):
    device = auth_ctx.get("device") or Device(auth_api_base)
    auth_ctx["device"] = device
    auth_ctx["register"] = device.register(auth_ctx["account"])


@when("我用该账号和正确密码调用登录接口")
def _when_login_with_correct_password(auth_ctx):
    account = auth_ctx["account"]
    auth_ctx["login"] = auth_ctx["device"].login(account["username"], account["password"])


@when("我用同一用户名搭配新的邮箱再次调用注册接口")
def _when_register_duplicate_username(auth_ctx):
    account = auth_ctx["account"]
    other = _new_account()
    auth_ctx["register"] = auth_ctx["device"].register(
        {"username": account["username"], "email": other["email"], "password": account["password"]}
    )


@when("我用同一邮箱搭配新的用户名再次调用注册接口")
def _when_register_duplicate_email(auth_ctx):
    account = auth_ctx["account"]
    other = _new_account()
    auth_ctx["register"] = auth_ctx["device"].register(
        {"username": other["username"], "email": account["email"], "password": account["password"]}
    )


@when("我用登录得到的刷新令牌调用刷新接口")
def _when_refresh_with_token(auth_ctx):
    tokens = auth_ctx["login"]["tokens"]
    auth_ctx["old_tokens"] = tokens
    auth_ctx["refresh"] = auth_ctx["device"].refresh(tokens["refresh_token"])


@when("我再次使用同一个旧刷新令牌调用刷新接口")
def _when_refresh_replay_old_token(auth_ctx):
    auth_ctx["refresh_replay"] = auth_ctx["device"].refresh(
        auth_ctx["old_tokens"]["refresh_token"]
    )


@when("我在设备A上调用登出接口")
def _when_logout_device_a(auth_ctx):
    device_a = auth_ctx["device_a"]
    auth_ctx["logout"] = device_a["device"].logout(device_a["tokens"]["access_token"])


@when("我用错误的旧密码和合法的新密码调用修改密码接口")
def _when_change_password_wrong_old(auth_ctx):
    account = auth_ctx["account"]
    token = auth_ctx["login"]["tokens"]["access_token"]
    auth_ctx["change"] = auth_ctx["device"].change_password(
        token, f"Wrong-{account['password']}", auth_ctx["new_password"]
    )


@when("我用正确的旧密码和合法的新密码调用修改密码接口")
def _when_change_password_correct_old(auth_ctx):
    account = auth_ctx["account"]
    token = auth_ctx["login"]["tokens"]["access_token"]
    auth_ctx["change"] = auth_ctx["device"].change_password(
        token, account["password"], auth_ctx["new_password"]
    )


@when("我改用新密码调用登录接口")
def _when_login_with_new_password(auth_ctx):
    auth_ctx["login_new_password"] = auth_ctx["device"].login(
        auth_ctx["account"]["username"], auth_ctx["new_password"]
    )


@when("我改用旧密码调用登录接口")
def _when_login_with_old_password(auth_ctx):
    auth_ctx["login_old_password"] = auth_ctx["device"].login(
        auth_ctx["account"]["username"], auth_ctx["account"]["password"]
    )


# ==================== Then ====================

@then(parsers.parse('注册接口返回成功并提示 "{expected}"'))
def _then_register_succeeded(auth_ctx, expected):
    result = auth_ctx["register"]
    assert result["status"] in (200, 201), f"期望注册成功（2xx），实际 {result}"
    assert result["message"] == expected, f"期望提示 {expected!r}，实际 {result['message']!r}"


@then(parsers.parse('注册接口返回状态码 {expected:d} 并提示 "{message}"'))
def _then_register_rejected(auth_ctx, expected, message):
    result = auth_ctx["register"]
    assert result["status"] == expected, f"期望状态码 {expected}，实际 {result}"
    assert result["message"] == message, f"期望提示 {message!r}，实际 {result['message']!r}"


@then("登录接口返回 200 且下发访问令牌与刷新令牌")
def _then_login_returns_tokens(auth_ctx):
    result = auth_ctx["login"]
    assert result["status"] == 200, f"期望登录 200，实际 {result['status']}"
    assert result["parsed"], "登录响应体为空或不是 AuthResponse"
    tokens = result["parsed"]["tokens"]
    now = int(time.time())
    assert tokens["access_token"], f"access_token 为空：{tokens}"
    assert tokens["refresh_token"], f"refresh_token 为空：{tokens}"
    assert tokens["access_token_expires_at"] > now, f"access_token 过期时间不是未来时间：{tokens}"
    assert tokens["refresh_token_expires_at"] > now, f"refresh_token 过期时间不是未来时间：{tokens}"


@then("登录响应中的用户名与邮箱与注册信息一致")
def _then_login_user_matches_account(auth_ctx):
    user = auth_ctx["login"]["parsed"]["user"]
    account = auth_ctx["account"]
    assert user["username"] == account["username"], f"用户名不一致：{user} vs {account}"
    assert user["email"] == account["email"], f"邮箱不一致：{user} vs {account}"


@then("登录响应用户信息包含角色列表与所属项目列表")
def _then_login_user_has_roles_and_projects(auth_ctx):
    user = auth_ctx["login"]["parsed"]["user"]
    assert user["id"] > 0, f"用户 id 非法：{user}"
    # 角色与项目都由服务端按登录态回填：新账号可能为空集合，但字段/类型必须存在
    assert isinstance(user["roles"], list), f"roles 应为列表：{user}"
    assert all(isinstance(role, str) for role in user["roles"]), f"roles 元素应为字符串：{user}"
    assert isinstance(user["project_count"], int), f"projects 应为列表：{user}"
    assert user["project_count"] >= 0, f"projects 数量非法：{user}"


@then("用该访问令牌获取的当前用户信息与登录响应一致")
def _then_current_matches_login(auth_ctx):
    token = auth_ctx["login"]["parsed"]["tokens"]["access_token"]
    status, info = auth_ctx["device"].current(token)
    assert status == 200, f"/auth/current 期望 200，实际 {status}"
    assert info, "/auth/current 响应体为空"
    user = auth_ctx["login"]["parsed"]["user"]
    assert info["id"] == user["id"], f"id 不一致：{info} vs {user}"
    assert info["username"] == user["username"], f"username 不一致：{info} vs {user}"
    assert info["email"] == user["email"], f"email 不一致：{info} vs {user}"
    assert info["roles"] == user["roles"], f"roles 不一致：{info} vs {user}"
    assert info["project_count"] == user["project_count"], f"projects 不一致：{info} vs {user}"


@then("刷新接口返回 200 并下发一对新令牌")
def _then_refresh_returns_new_tokens(auth_ctx):
    result = auth_ctx["refresh"]
    assert result["status"] == 200, f"期望刷新 200，实际 {result['status']}"
    tokens = result["tokens"] or {}
    now = int(time.time())
    assert tokens.get("access_token"), f"新 access_token 为空：{tokens}"
    assert tokens.get("refresh_token"), f"新 refresh_token 为空：{tokens}"
    assert tokens["access_token_expires_at"] > now, f"新 access_token 过期时间非法：{tokens}"
    assert tokens["refresh_token_expires_at"] > now, f"新 refresh_token 过期时间非法：{tokens}"


@then("新访问令牌与旧访问令牌不同")
def _then_new_tokens_differ_from_old(auth_ctx):
    old = auth_ctx["old_tokens"]
    new = auth_ctx["refresh"]["tokens"]
    assert new["access_token"] != old["access_token"], "刷新后 access_token 未变化"
    assert new["refresh_token"] != old["refresh_token"], "刷新后 refresh_token 未轮换"


@then("刷新接口返回 401 且响应体为空")
def _then_replay_rejected(auth_ctx):
    result = auth_ctx["refresh_replay"]
    assert result["status"] == 401, f"旧 refresh token 应被拒绝，实际 {result['status']}"
    assert result["raw"] == b"", f"期望空响应体，实际 {result['raw']!r}"


@then(parsers.parse('登出接口返回成功并提示 "{expected}"'))
def _then_logout_succeeded(auth_ctx, expected):
    result = auth_ctx["logout"]
    assert result["status"] == 200, f"期望登出 200，实际 {result} "
    assert result["message"] == expected, f"期望提示 {expected!r}，实际 {result['message']!r}"


@then("设备A再次获取当前用户信息返回 401")
def _then_device_a_session_invalid(auth_ctx):
    device_a = auth_ctx["device_a"]
    status, _ = device_a["device"].current(device_a["tokens"]["access_token"])
    assert status == 401, f"登出后设备A应 401，实际 {status}"


@then("设备B仍可获取当前用户信息并返回同一用户")
def _then_device_b_still_logged_in(auth_ctx):
    device_b = auth_ctx["device_b"]
    status, info = device_b["device"].current(device_b["tokens"]["access_token"])
    assert status == 200, f"设备B应保持登录（200），实际 {status}"
    assert info, "设备B /auth/current 响应体为空"
    assert info["username"] == auth_ctx["account"]["username"], f"设备B 用户不一致：{info}"


@then("设备A的刷新令牌不可再用于刷新")
def _then_device_a_refresh_invalid(auth_ctx):
    device_a = auth_ctx["device_a"]
    result = device_a["device"].refresh(device_a["tokens"]["refresh_token"])
    assert result["status"] == 401, f"登出后设备A的 refresh token 应失效，实际 {result['status']}"


@then(parsers.parse('修改密码接口返回 {expected:d} 并提示 "{message}"'))
def _then_change_password_result(auth_ctx, expected, message):
    result = auth_ctx["change"]
    assert result["status"] == expected, f"期望状态码 {expected}，实际 {result}"
    assert result["message"] == message, f"期望提示 {message!r}，实际 {result['message']!r}"


@then("用新密码登录接口返回 200")
def _then_login_with_new_password_ok(auth_ctx):
    result = auth_ctx["login_new_password"]
    assert result["status"] == 200, f"新密码应可登录（200），实际 {result['status']}"
    assert result["parsed"], "新密码登录响应体为空"


@then("用旧密码登录接口返回 401")
def _then_login_with_old_password_rejected(auth_ctx):
    result = auth_ctx["login_old_password"]
    assert result["status"] == 401, f"旧密码应登录失败（401），实际 {result['status']}"