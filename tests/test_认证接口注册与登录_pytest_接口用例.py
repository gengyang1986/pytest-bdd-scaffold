"""注册 / 登录接口 BDD 步骤（pytest-bdd + requests + 最小 protobuf 编解码）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/AuthController.java
  proto/auth.proto

注意：认证接口的请求/响应都是 application/x-protobuf（不是 JSON），
本文件用 utils/protobuf_min.py 做 wire-format 编解码，不依赖 protoc 生成物。
"""
import time
import uuid
from pathlib import Path

import pytest
import requests
from pytest_bdd import given, parsers, scenarios, then, when

from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

# 基于当前文件位置解析 feature 路径，避免工作目录不同导致的 FileNotFoundError
FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "api_auth_register_login.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
REGISTER_OK_MESSAGE = "注册成功"
# 注册接口当前成功后端返回 200（契约注释写 201），前置步骤两者都接受；
# 具体成功码断言由「新账号注册成功」场景单独校验。
REGISTER_SUCCESS_STATUS = (200, 201)


class AuthApi:
    """认证接口的最小客户端：请求体与响应体均为 protobuf 二进制。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": PROTOBUF_CONTENT_TYPE,
            "Accept": PROTOBUF_CONTENT_TYPE,
        })

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def register(self, username: str, email: str, password: str):
        """RegisterRequest{1:username, 2:email, 3:password}"""
        payload = pb.encode_message({1: username, 2: email, 3: password})
        resp = self.session.post(self._url("/auth/register"), data=payload, timeout=20)
        message = pb.parse_message_response(resp.content) if resp.content else ""
        return resp.status_code, message

    def login(self, username: str, password: str):
        """LoginRequest{1:username, 2:password}"""
        payload = pb.encode_message({1: username, 2: password})
        resp = self.session.post(self._url("/auth/login"), data=payload, timeout=20)
        parsed = None
        if resp.status_code == 200 and resp.content:
            parsed = pb.parse_auth_response(resp.content)
        return resp.status_code, resp.content, parsed

    def current_user(self, token: str = None):
        headers = {"satoken": token} if token else {}
        return self.session.get(self._url("/auth/current"), headers=headers, timeout=20)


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


def _new_account():
    """随机测试账号：保证用例可重复执行，不依赖环境里已有的账号。"""
    suffix = uuid.uuid4().hex[:12]
    return {
        "username": f"qa_api_{suffix}",
        "email": f"qa_api_{suffix}@example.com",
        "password": f"Apiqa{suffix}9!",
    }


# ==================== Given ====================

@given("我已通过接口注册了一个随机账号")
def _given_registered_account(api, ctx):
    account = _new_account()
    status, message = api.register(**account)
    # 前置只关心「注册是否成功」，不绑定具体成功码：
    # 当前后端 /api/auth/register 成功返回 200（契约注释写 201），
    # 具体成功码由「新账号注册成功」场景单独断言，避免一处成功码差异阻塞其余场景。
    assert status in REGISTER_SUCCESS_STATUS, (
        f"前置注册失败：status={status} message={message!r}"
    )
    assert message == REGISTER_OK_MESSAGE, f"前置注册提示异常：{message!r}"
    ctx["account"] = account


# ==================== When ====================

@when("我用随机账号通过接口注册")
def _when_register_random(api, ctx):
    account = _new_account()
    status, message = api.register(**account)
    ctx["account"] = account
    ctx["response"] = {"status": status, "message": message}


@when("我用同一用户名再次注册")
def _when_register_same_username(api, ctx):
    account = ctx["account"]
    other = _new_account()
    status, message = api.register(account["username"], other["email"], account["password"])
    ctx["response"] = {"status": status, "message": message}


@when("我用同一邮箱但不同用户名注册")
def _when_register_same_email(api, ctx):
    account = ctx["account"]
    other = _new_account()
    status, message = api.register(other["username"], account["email"], account["password"])
    ctx["response"] = {"status": status, "message": message}


@when("我用该账号和正确密码登录")
def _when_login_with_correct_password(api, ctx):
    account = ctx["account"]
    status, raw, parsed = api.login(account["username"], account["password"])
    ctx["response"] = {"status": status, "raw": raw, "parsed": parsed}


@when("我用该账号和错误密码登录")
def _when_login_with_wrong_password(api, ctx):
    account = ctx["account"]
    status, raw, parsed = api.login(account["username"], "Wrong-" + account["password"])
    ctx["response"] = {"status": status, "raw": raw, "parsed": parsed}


@when("我用不存在的账号和某个密码登录")
def _when_login_with_unknown_user(api, ctx):
    username = f"no_such_user_{uuid.uuid4().hex[:10]}"
    status, raw, parsed = api.login(username, "Whatever123456")
    ctx["response"] = {"status": status, "raw": raw, "parsed": parsed}


@when("我不带令牌请求当前用户信息")
def _when_current_without_token(api, ctx):
    resp = api.current_user()
    ctx["response"] = {"status": resp.status_code, "raw": resp.content}


# ==================== Then ====================

@then(parsers.parse("接口响应状态码为 {expected:d}"))
def _then_status_code(ctx, expected):
    response = ctx["response"]
    assert response["status"] == expected, (
        f"期望状态码 {expected}，实际 {response['status']}；响应内容：{response}"
    )


@then(parsers.parse('响应提示为 "{expected}"'))
def _then_message(ctx, expected):
    actual = ctx["response"].get("message")
    assert actual == expected, f"期望提示 {expected!r}，实际 {actual!r}"


@then("登录响应应包含有效的访问令牌与刷新令牌")
def _then_valid_tokens(ctx):
    parsed = ctx["response"].get("parsed")
    assert parsed, "登录响应体为空或不是 AuthResponse，无法解析令牌"
    tokens = parsed["tokens"]
    assert tokens["access_token"], "access_token 为空"
    assert tokens["refresh_token"], "refresh_token 为空"
    now = int(time.time())
    assert tokens["access_token_expires_at"] > now, f"access_token 过期时间不是未来时间：{tokens}"
    assert tokens["refresh_token_expires_at"] > now, f"refresh_token 过期时间不是未来时间：{tokens}"


@then("登录响应中的用户名与邮箱应与注册信息一致")
def _then_user_info_matches(ctx):
    account = ctx["account"]
    user = ctx["response"]["parsed"]["user"]
    assert user["username"] == account["username"], f"用户名不一致：{user} vs {account}"
    assert user["email"] == account["email"], f"邮箱不一致：{user} vs {account}"
    assert isinstance(user["roles"], list), f"roles 应为列表：{user}"


@then("使用返回的访问令牌可以获取当前用户信息")
def _then_current_user(api, ctx):
    token = ctx["response"]["parsed"]["tokens"]["access_token"]
    resp = api.current_user(token)
    assert resp.status_code == 200, f"/auth/current 期望 200，实际 {resp.status_code}"
    info = pb.parse_user_info(resp.content)
    assert info["username"] == ctx["account"]["username"], f"当前用户与登录用户不一致：{info}"


@then("登录响应体为空")
def _then_empty_body(ctx):
    raw = ctx["response"].get("raw")
    assert raw == b"", f"期望空响应体（401），实际 {raw!r}"