"""全局用户与角色管理 BDD 步骤（pytest-bdd + api/client.ApiClient）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/UserController.java
    GET    /api/users?page=&size=&q=  → {content,total,page,size}，q 模糊匹配用户名/邮箱，新建在前（id 倒序）
    POST   /api/users                 → 201，仅 sysadmin，密码后端加盐哈希（响应不含密码/盐）
    PUT    /api/users/{id}            → 200，password 留空 = 不修改；仅 sysadmin
    DELETE /api/users/{id}            → 200；不存在 404；删自己 / 最后一个 sysadmin 409；仅 sysadmin
  src/main/java/com/lambdatest/app/controller/RoleController.java
    GET    /api/roles                 → [{id,name}]
  src/main/java/com/lambdatest/app/controller/TestController.java
    GET    /api/test/role-list        → SaResult{code,msg,data:[角色名]}
    GET    /api/test/permission-list  → SaResult{code,msg,data:[权限名]}
  src/main/java/com/lambdatest/app/config/ApiLoginFilter.java
    除 /api/auth/** 外所有 /api/** 都要求登录态（请求头 satoken）

配置只从环境变量读取（不硬编码地址 / 账号 / Token）：
  API_BASE_URL（或 BASE_URL / UI_BASE_URL） 被测服务地址
  API_TOKEN（或 SATOKEN / SYSADMIN_TOKEN）  已登录会话令牌
  或 API_USERNAME + API_PASSWORD            由用例调用 /api/auth/login 换取令牌（protobuf）
"""
from __future__ import annotations

import uuid

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env
from utils import protobuf_min as pb

scenarios("../features/user_and_role_administration.feature")

API_PREFIX = "/api"
PROTOBUF_HEADERS = {"Content-Type": "application/x-protobuf", "Accept": "application/x-protobuf"}


# ==================== fixtures ====================

def _base_url() -> str:
    for name in ("API_BASE_URL", "BASE_URL", "UI_BASE_URL"):
        value = env.get(name)
        if value:
            return value.rstrip("/")
    return ""


@pytest.fixture(scope="session")
def api() -> ApiClient:
    base_url = _base_url()
    if not base_url:
        pytest.skip(
            "缺少环境变量 API_BASE_URL（或 BASE_URL / UI_BASE_URL）：请在「环境管理」中配置被测服务地址"
        )
    return ApiClient(base_url=base_url)


def _login_with_env_credentials(api: ApiClient) -> str:
    """用环境里配置的账号换取 satoken（登录接口是 protobuf：LoginRequest{1:username,2:password}）。"""
    username = env.get("API_USERNAME")
    password = env.get("API_PASSWORD")
    if not (username and password):
        return ""
    resp = api.post(
        f"{API_PREFIX}/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers=PROTOBUF_HEADERS,
    )
    assert resp.status_code == 200, (
        f"使用 API_USERNAME/API_PASSWORD 登录失败：{resp.status_code} {resp.text[:200]}"
    )
    token = pb.parse_auth_response(resp.content or b"").get("tokens", {}).get("access_token") or ""
    assert token, "登录成功但响应里没有 access_token"
    return token


@pytest.fixture(scope="session")
def auth_headers(api: ApiClient) -> dict:
    """登录态请求头：优先用环境里的令牌，其次用环境里的账号登录换取。"""
    for name in ("API_TOKEN", "SATOKEN", "SYSADMIN_TOKEN"):
        token = env.get(name)
        if token:
            return {"satoken": token}
    token = _login_with_env_credentials(api)
    if not token:
        pytest.skip(
            "缺少登录态：请配置 API_TOKEN（或 SATOKEN / SYSADMIN_TOKEN），或 API_USERNAME + API_PASSWORD"
        )
    return {"satoken": token}


@pytest.fixture
def ctx(api: ApiClient, auth_headers: dict):
    """场景内共享数据；场景结束兜底清理本场景创建的临时用户（幂等）。"""
    data: dict = {}
    yield data
    user_id = data.get("temp_user_id")
    if user_id:
        try:
            api.delete(f"{API_PREFIX}/users/{user_id}", headers=auth_headers)
        except Exception:  # 清理失败不掩盖真正的断言结果
            pass


# ==================== 小工具 ====================

def _list_users(api: ApiClient, headers: dict, page: int = 0, size: int = 20, keyword: str | None = None):
    params: dict = {"page": page, "size": size}
    if keyword:
        params["q"] = keyword
    return api.get(f"{API_PREFIX}/users", headers=headers, params=params)


def _expect_json(resp, what: str):
    assert resp.status_code == 200, f"{what} 期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    try:
        return resp.json()
    except ValueError:
        raise AssertionError(f"{what} 响应不是 JSON：{resp.text[:300]}")


def _page_body(api: ApiClient, headers: dict, page: int, size: int, keyword: str | None = None) -> dict:
    resp = _list_users(api, headers, page=page, size=size, keyword=keyword)
    body = _expect_json(resp, "查询全局用户列表")
    assert isinstance(body, dict), f"分页查询应返回对象 {{content,total,page,size}}，实际：{body!r}"
    return body


# ==================== Given ====================

@given("我已登录并有权限读取全局用户列表")
def _given_can_read_users(api: ApiClient, auth_headers: dict, ctx):
    body = _page_body(api, auth_headers, page=0, size=1)
    ctx["bootstrap"] = body


@given("我已使用具备 sysadmin 角色的登录态")
def _given_sysadmin_session(api: ApiClient, auth_headers: dict, ctx):
    resp = api.get(f"{API_PREFIX}/test/role-list", headers=auth_headers)
    body = _expect_json(resp, "查询当前登录用户角色清单")
    roles = body.get("data") or []
    assert isinstance(roles, list), f"角色清单 data 应为列表：{body!r}"
    assert "sysadmin" in roles, (
        f"当前登录态不是 sysadmin（系统角色：{roles}）；新建/编辑/删除用户需要 sysadmin，"
        f"请把 API_TOKEN 对应的账号换成 sysadmin，或用 API_USERNAME/API_PASSWORD 配置 sysadmin 账号"
    )
    ctx["operator_roles"] = roles


# ==================== When ====================

@when(parsers.parse("我按页大小 {size:d} 请求第 {page:d} 页用户列表"))
def _when_request_user_page(api: ApiClient, auth_headers: dict, ctx, size: int, page: int):
    ctx["page_size"] = size
    ctx["page_body"] = _page_body(api, auth_headers, page=page, size=size)


@when("我用列表中一个用户名的前缀作为关键词按同样页大小检索")
def _when_search_by_keyword_prefix(api: ApiClient, auth_headers: dict, ctx):
    content = ctx["page_body"].get("content") or []
    assert content, "第 0 页没有用户，无法从真实数据生成检索关键词（请检查环境数据）"
    username = str(content[0].get("username") or "")
    assert username, f"列表项缺少 username：{content[0]!r}"
    keyword = username[:4] if len(username) > 4 else username
    ctx["search_keyword"] = keyword
    ctx["search_body"] = _page_body(api, auth_headers, page=0, size=ctx["page_size"], keyword=keyword)


@when("我创建一个用户名与邮箱都随机生成的临时用户")
def _when_create_temp_user(api: ApiClient, auth_headers: dict, ctx):
    suffix = uuid.uuid4().hex[:10]
    payload = {
        "username": f"bdd_user_{suffix}",
        "email": f"bdd_user_{suffix}@example.com",
        "password": f"Bdd{uuid.uuid4().hex[:8]}9!",
    }
    resp = api.post(f"{API_PREFIX}/users", headers=auth_headers, json=payload)
    assert resp.status_code == 201, (
        f"新建用户期望 201，实际 {resp.status_code}：{resp.text[:300]}"
        f"（403 通常表示当前登录账号不是 sysadmin）"
    )
    created = resp.json()
    assert created.get("id"), f"新建用户未返回 id：{created!r}"
    ctx["create_payload"] = payload
    ctx["create_body"] = created
    ctx["temp_user_id"] = created["id"]


@when("我把该临时用户的邮箱改为另一个随机邮箱且密码留空")
def _when_update_temp_user(api: ApiClient, auth_headers: dict, ctx):
    user_id = ctx["temp_user_id"]
    payload = {
        "username": ctx["create_payload"]["username"],
        "email": f"bdd_upd_{uuid.uuid4().hex[:10]}@example.com",
        "password": "",
    }
    resp = api.put(f"{API_PREFIX}/users/{user_id}", headers=auth_headers, json=payload)
    assert resp.status_code == 200, (
        f"编辑用户 {user_id} 期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    )
    ctx["update_payload"] = payload
    ctx["update_body"] = resp.json()


@when("我删除该临时用户")
def _when_delete_temp_user(api: ApiClient, auth_headers: dict, ctx):
    user_id = ctx["temp_user_id"]
    resp = api.delete(f"{API_PREFIX}/users/{user_id}", headers=auth_headers)
    assert resp.status_code == 200, (
        f"删除临时用户 {user_id} 期望 200，实际 {resp.status_code}：{resp.text[:300]}"
        f"（409 表示该用户仍被业务数据引用）"
    )
    ctx["deleted_user_id"] = user_id
    # 已删除成功：避免 ctx 兜底清理再删一次（那一步会拿到 404）
    ctx["temp_user_id"] = None


@when("我请求平台角色列表")
def _when_request_roles(api: ApiClient, auth_headers: dict, ctx):
    resp = api.get(f"{API_PREFIX}/roles", headers=auth_headers)
    ctx["roles_body"] = _expect_json(resp, "查询平台角色列表")


@when("我请求当前登录用户的角色清单与权限清单")
def _when_request_my_roles_and_permissions(api: ApiClient, auth_headers: dict, ctx):
    role_resp = api.get(f"{API_PREFIX}/test/role-list", headers=auth_headers)
    perm_resp = api.get(f"{API_PREFIX}/test/permission-list", headers=auth_headers)
    ctx["my_roles_body"] = _expect_json(role_resp, "查询当前登录用户角色清单")
    ctx["my_perms_body"] = _expect_json(perm_resp, "查询当前登录用户权限清单")


# ==================== Then ====================

@then("用户列表响应应为服务端分页结构")
def _then_page_structure(ctx):
    body = ctx["page_body"]
    for key in ("content", "total", "page", "size"):
        assert key in body, f"分页结构缺少字段 {key}（实际字段：{sorted(body)}）"
    assert isinstance(body["content"], list), f"content 应为数组：{body['content']!r}"
    assert isinstance(body["total"], int) and body["total"] >= 0, f"total 应为非负整数：{body['total']!r}"
    assert body["size"] == ctx["page_size"], (
        f"响应 size 应回显请求页大小 {ctx['page_size']}，实际 {body['size']!r}"
    )
    assert len(body["content"]) <= body["size"], (
        f"单页返回条数 {len(body['content'])} 超过页大小 {body['size']}"
    )
    for user in body["content"]:
        for key in ("id", "username", "email"):
            assert key in user, f"用户项缺少字段 {key}：{user!r}"


@then("该页用户按新建在前排列且互不重复")
def _then_page_order_and_unique(ctx):
    ids = [user["id"] for user in ctx["page_body"]["content"]]
    assert len(ids) == len(set(ids)), f"同一页出现重复用户：{ids}"
    assert ids == sorted(ids, reverse=True), f"用户列表未按新建在前（id 倒序）排列：{ids}"


@then("检索结果应全部匹配该关键词")
def _then_search_results_match(ctx):
    keyword = ctx["search_keyword"]
    content = ctx["search_body"].get("content") or []
    assert content, f"关键词 {keyword!r} 应至少命中刚才列表里取到的用户，实际 0 条"
    for user in content:
        haystack = f"{user.get('username') or ''} {user.get('email') or ''}".lower()
        assert keyword.lower() in haystack, (
            f"检索结果里出现不匹配关键词 {keyword!r} 的用户：{user!r}"
        )
    ids = [user["id"] for user in content]
    assert ids == sorted(ids, reverse=True), f"检索结果未按新建在前（id 倒序）排列：{ids}"


@then("检索命中的总数不应超过全量用户总数")
def _then_search_total_not_exceed(ctx):
    total_all = ctx["page_body"]["total"]
    total_hit = ctx["search_body"].get("total")
    assert isinstance(total_hit, int) and total_hit >= 0, f"检索 total 应为非负整数：{total_hit!r}"
    assert total_hit <= total_all, f"关键词检索命中总数 {total_hit} 超过全量用户总数 {total_all}"


@then("新建用户应返回 201 且回显用户名与邮箱")
def _then_created_echo(ctx):
    created = ctx["create_body"]
    payload = ctx["create_payload"]
    assert created.get("id"), f"新建用户缺少 id：{created!r}"
    assert created.get("username") == payload["username"], (
        f"回显用户名与请求不一致：{created.get('username')!r} != {payload['username']!r}"
    )
    assert created.get("email") == payload["email"], (
        f"回显邮箱与请求不一致：{created.get('email')!r} != {payload['email']!r}"
    )


@then("新建用户响应不应包含密码")
def _then_no_password_leak(ctx):
    keys = {str(key).lower() for key in ctx["create_body"]}
    leaked = [key for key in keys if "password" in key or "salt" in key]
    assert not leaked, f"新建用户响应泄露了密码/盐字段：{sorted(leaked)}"


@then("编辑后该用户的用户名不变而邮箱已更新")
def _then_updated(api: ApiClient, auth_headers: dict, ctx):
    user_id = ctx["temp_user_id"]
    updated = ctx["update_body"]
    assert updated.get("id") == user_id, f"编辑响应 id 不一致：{updated!r}"
    assert updated.get("username") == ctx["create_payload"]["username"], (
        f"编辑不应改变用户名：{updated.get('username')!r}"
    )
    new_email = ctx["update_payload"]["email"]
    assert updated.get("email") == new_email, f"编辑后邮箱未更新：{updated.get('email')!r} != {new_email!r}"
    # 用新邮箱反查，确认编辑结果真的落库（而不是只在响应里回显）
    body = _page_body(api, auth_headers, page=0, size=20, keyword=new_email)
    hits = [user for user in body.get("content") or [] if user.get("id") == user_id]
    assert len(hits) == 1, f"按新邮箱 {new_email!r} 检索不到用户 {user_id}：{body!r}"
    assert hits[0].get("email") == new_email, f"检索到的用户邮箱不是新邮箱：{hits[0]!r}"


@then("该用户已从全局用户中删除")
def _then_user_deleted(api: ApiClient, auth_headers: dict, ctx):
    user_id = ctx["deleted_user_id"]
    keyword = ctx["update_payload"]["email"]
    body = _page_body(api, auth_headers, page=0, size=20, keyword=keyword)
    still_there = [user for user in body.get("content") or [] if user.get("id") == user_id]
    assert not still_there, f"用户 {user_id} 删除后仍能被检索到：{still_there!r}"


@then("再次删除同一用户应返回 404")
def _then_delete_again_404(api: ApiClient, auth_headers: dict, ctx):
    user_id = ctx["deleted_user_id"]
    resp = api.delete(f"{API_PREFIX}/users/{user_id}", headers=auth_headers)
    assert resp.status_code == 404, (
        f"重复删除用户 {user_id} 期望 404，实际 {resp.status_code}：{resp.text[:300]}"
    )


@then("角色列表应为非空数组且每项包含 id 与名称并互不重复")
def _then_roles_shape(ctx):
    roles = ctx["roles_body"]
    assert isinstance(roles, list), f"角色列表应为数组，实际：{roles!r}"
    assert roles, "角色列表不应为空（平台至少有 sysadmin 等系统角色）"
    names = []
    for role in roles:
        assert isinstance(role, dict), f"角色项应为对象：{role!r}"
        assert role.get("id") is not None, f"角色项缺少 id：{role!r}"
        name = role.get("name")
        assert isinstance(name, str) and name.strip(), f"角色项缺少名称：{role!r}"
        names.append(name)
    assert len(names) == len(set(names)), f"角色名重复：{names}"
    ctx["role_names"] = set(names)


@then("角色清单与权限清单响应应为成功结构且数据为列表")
def _then_my_roles_and_perms(ctx):
    for label, body in (("角色清单", ctx["my_roles_body"]), ("权限清单", ctx["my_perms_body"])):
        assert isinstance(body, dict), f"{label} 应为 SaResult 对象，实际：{body!r}"
        assert body.get("code") == 200, f"{label} 未返回成功结构：{body!r}"
        data = body.get("data")
        assert isinstance(data, list), f"{label} 的 data 应为数组：{data!r}"
        for item in data:
            assert isinstance(item, str) and item.strip(), f"{label} 含空值或非字符串：{data!r}"
    ctx["my_role_names"] = set(ctx["my_roles_body"]["data"])


@then("当前登录用户的系统角色应都能在平台角色列表中找到")
def _then_my_roles_in_platform_roles(ctx):
    missing = ctx["my_role_names"] - ctx["role_names"]
    assert not missing, (
        f"当前登录用户的系统角色 {sorted(missing)} 不在平台角色列表 {sorted(ctx['role_names'])} 中"
    )