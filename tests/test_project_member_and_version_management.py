"""项目成员与项目版本管理 BDD 步骤（pytest-bdd + requests）。

被测契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/TestProjectController.java
    GET    /api/test-projects/mine                        我参与的项目（排除归档）
    GET    /api/test-projects/{id}                        项目详情；非成员 → 404（不泄露存在性）
    GET    /api/test-projects/{id}/members                成员列表；非成员 → 200 []
    POST   /api/test-projects/{id}/members                添加成员（项目管理员）
    PUT    /api/test-projects/{id}/members/{userId}/roles 覆盖式改项目级角色
    DELETE /api/test-projects/{id}/members/{userId}       移除成员
    POST   /api/test-projects                             创建项目（创建者自动成为成员 + 项目级 admin）
  src/main/java/com/lambdatest/app/controller/ProjectVersionController.java
    GET/POST   /api/projects/{projectId}/versions
    PUT/DELETE /api/projects/{projectId}/versions/{versionId}
  src/main/java/com/lambdatest/app/repo/RepoAccessGuard.java（成员 404 / 非管理员 403 口径）

认证：/auth/register、/auth/login 为 application/x-protobuf（用 utils/protobuf_min 编解码），
其余接口为 JSON，令牌放 satoken 请求头。所有地址与账号均由环境/随机账号提供，不含硬编码值。
"""
import uuid

import pytest
import requests
from pytest_bdd import given, scenarios, then, when

from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

scenarios("../features/project_member_and_version_management.feature")

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
REGISTER_OK_MESSAGE = "注册成功"

ADMIN_ROLE = "admin"
READER_ROLE = "reader"
MANAGER_ROLE = "manager"
STATUS_UNRELEASED = "unreleased"
STATUS_RELEASED = "released"


class ProjectApi:
    """项目 / 版本 / 成员接口的最小客户端（地址只来自环境变量）。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()

    # ---------- 基础 ----------
    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    @staticmethod
    def _auth(token: str | None) -> dict:
        return {"satoken": token} if token else {}

    def _protobuf_post(self, path: str, fields: dict) -> requests.Response:
        headers = {"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE}
        return self.session.post(
            self._url(path), data=pb.encode_message(fields), headers=headers, timeout=20
        )

    def _json_request(self, method: str, token: str | None, path: str, payload=None) -> requests.Response:
        return self.session.request(
            method, self._url(path), json=payload, headers=self._auth(token), timeout=20
        )

    # ---------- 认证（protobuf） ----------
    def register(self, account: dict):
        """RegisterRequest{1:username, 2:email, 3:password}"""
        resp = self._protobuf_post(
            "/auth/register",
            {1: account["username"], 2: account["email"], 3: account["password"]},
        )
        message = pb.parse_message_response(resp.content) if resp.content else ""
        return resp.status_code, message

    def login(self, account: dict):
        """LoginRequest{1:username, 2:password} → (access_token, userId)"""
        resp = self._protobuf_post("/auth/login", {1: account["username"], 2: account["password"]})
        assert resp.status_code == 200, f"登录失败：status={resp.status_code} body={resp.text[:200]}"
        parsed = pb.parse_auth_response(resp.content)
        token = parsed["tokens"]["access_token"]
        user_id = parsed["user"]["id"]
        assert token, "登录响应中的访问令牌为空"
        assert user_id, "登录响应中的用户 id 为空"
        return token, user_id

    # ---------- 项目 ----------
    def create_project(self, token: str, name: str, code: str, version: str) -> requests.Response:
        return self._json_request("POST", token, "/test-projects", {
            "name": name,
            "code": code,
            "version": version,
            "description": "BDD 自动创建的项目",
            "status": "active",
        })

    def my_projects(self, token: str) -> requests.Response:
        return self._json_request("GET", token, "/test-projects/mine")

    def project_detail(self, token: str, project_id) -> requests.Response:
        return self._json_request("GET", token, f"/test-projects/{project_id}")

    # ---------- 项目版本 ----------
    def list_versions(self, token: str, project_id) -> requests.Response:
        return self._json_request("GET", token, f"/projects/{project_id}/versions")

    def create_version(self, token: str, project_id, name: str,
                       status: str = STATUS_UNRELEASED, sort_order: int = 0) -> requests.Response:
        return self._json_request("POST", token, f"/projects/{project_id}/versions", {
            "name": name, "status": status, "sortOrder": sort_order,
        })

    def update_version(self, token: str, project_id, version_id, payload: dict) -> requests.Response:
        return self._json_request("PUT", token, f"/projects/{project_id}/versions/{version_id}", payload)

    def delete_version(self, token: str, project_id, version_id) -> requests.Response:
        return self._json_request("DELETE", token, f"/projects/{project_id}/versions/{version_id}")

    # ---------- 项目成员 ----------
    def list_members(self, token: str, project_id) -> requests.Response:
        return self._json_request("GET", token, f"/test-projects/{project_id}/members")

    def add_member(self, token: str, project_id, user_id, role: str) -> requests.Response:
        return self._json_request("POST", token, f"/test-projects/{project_id}/members", {
            "userId": user_id, "role": role,
        })

    def update_member_roles(self, token: str, project_id, user_id, roles: list) -> requests.Response:
        return self._json_request(
            "PUT", token, f"/test-projects/{project_id}/members/{user_id}/roles", {"roles": roles}
        )

    def remove_member(self, token: str, project_id, user_id) -> requests.Response:
        return self._json_request("DELETE", token, f"/test-projects/{project_id}/members/{user_id}")


# ==================== fixtures ====================

@pytest.fixture(scope="session")
def api():
    try:
        base_url = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    return ProjectApi(base_url)


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


# ==================== 辅助 ====================

def _new_account(prefix: str) -> dict:
    """随机账号：不依赖环境里既有账号，用例可重复执行。"""
    suffix = uuid.uuid4().hex[:10]
    return {
        "username": f"{prefix}_{suffix}",
        "email": f"{prefix}_{suffix}@example.com",
        "password": f"Pqa{suffix}9",
    }


def _register_and_login(api: ProjectApi, prefix: str) -> dict:
    account = _new_account(prefix)
    status, message = api.register(account)
    assert status in (200, 201), f"注册失败：status={status} message={message!r}"
    assert message == REGISTER_OK_MESSAGE, f"注册提示异常：{message!r}"
    token, user_id = api.login(account)
    return {"account": account, "token": token, "userId": user_id, "username": account["username"]}


def _body(resp: requests.Response):
    try:
        return resp.json()
    except ValueError:
        return None


def _versions_by_id(api: ProjectApi, ctx: dict) -> list:
    resp = api.list_versions(ctx["admin"]["token"], ctx["project"]["id"])
    assert resp.status_code == 200, f"版本列表查询失败：{resp.status_code} {resp.text[:200]}"
    payload = _body(resp)
    assert isinstance(payload, list), f"版本列表应为数组：{payload}"
    return payload


def _members(api: ProjectApi, ctx: dict) -> list:
    resp = api.list_members(ctx["admin"]["token"], ctx["project"]["id"])
    assert resp.status_code == 200, f"成员列表查询失败：{resp.status_code} {resp.text[:200]}"
    payload = _body(resp)
    assert isinstance(payload, list), f"成员列表应为数组：{payload}"
    return payload


def _find_member(members: list, user_id) -> dict | None:
    for member in members:
        if member.get("userId") == user_id:
            return member
    return None


# ==================== Given ====================

@given("我已注册并登录一个新的项目管理员账号")
def _given_admin_account(api, ctx):
    ctx["admin"] = _register_and_login(api, "qa_proj_admin")


@given("我用该账号创建了一个测试项目")
def _given_created_project(api, ctx):
    suffix = uuid.uuid4().hex[:8]
    project = {
        "name": f"QA项目_{suffix}",
        "code": f"QAP{suffix.upper()}",
        "version": f"V1.{suffix}",
    }
    resp = api.create_project(ctx["admin"]["token"], project["name"], project["code"], project["version"])
    assert resp.status_code == 201, f"前置创建项目失败：status={resp.status_code} body={resp.text[:200]}"
    body = _body(resp) or {}
    assert body.get("id"), f"创建项目响应缺少 id：{body}"
    project["id"] = body["id"]
    ctx["project"] = project


@given("我已注册并登录另一个普通用户")
def _given_other_user(api, ctx):
    ctx["other"] = _register_and_login(api, "qa_proj_member")


@given("我已注册并登录一个与该账号无关的非成员用户")
def _given_outsider_user(api, ctx):
    ctx["outsider"] = _register_and_login(api, "qa_proj_outsider")


@given("该项目已有一名只读角色的成员")
def _given_reader_member(api, ctx):
    member = _register_and_login(api, "qa_proj_reader")
    resp = api.add_member(ctx["admin"]["token"], ctx["project"]["id"], member["userId"], READER_ROLE)
    assert resp.status_code == 200, f"前置添加只读成员失败：status={resp.status_code} body={resp.text[:200]}"
    # 角色写入后重新登录，确保后续以成员身份使用最新令牌
    token, user_id = api.login(member["account"])
    member["token"], member["userId"] = token, user_id
    ctx["reader_member"] = member


# ==================== When / Then：查看项目列表与详情 ====================

@when("我查询我参与的项目列表与该项目详情")
def _when_list_and_detail(api, ctx):
    ctx["my_projects_resp"] = api.my_projects(ctx["admin"]["token"])
    ctx["detail_resp"] = api.project_detail(ctx["admin"]["token"], ctx["project"]["id"])


@then("项目列表中应包含我创建的项目")
def _then_list_contains_project(ctx):
    resp = ctx["my_projects_resp"]
    assert resp.status_code == 200, f"我的项目列表查询失败：{resp.status_code}"
    payload = _body(resp)
    assert isinstance(payload, list), f"我的项目列表应为数组：{payload}"
    ids = [item.get("id") for item in payload]
    assert ctx["project"]["id"] in ids, f"我参与的项目列表缺少新项目：expect={ctx['project']['id']} actual={ids}"


@then("项目详情中的名称、代码与版本应与创建时一致")
def _then_detail_matches(ctx):
    resp = ctx["detail_resp"]
    assert resp.status_code == 200, f"项目详情查询失败：{resp.status_code} body={resp.text[:200]}"
    body = _body(resp) or {}
    assert body.get("name") == ctx["project"]["name"], f"项目名称不一致：{body}"
    assert body.get("code") == ctx["project"]["code"], f"项目代码不一致：{body}"
    assert body.get("version") == ctx["project"]["version"], f"项目版本不一致：{body}"


@then("项目详情应带有非空的项目编号与 active 状态")
def _then_detail_id_and_status(ctx):
    body = _body(ctx["detail_resp"]) or {}
    assert isinstance(body.get("id"), int) and body["id"] > 0, f"项目编号无效：{body}"
    assert body.get("status") == "active", f"新建项目状态应为 active：{body}"


# ==================== When / Then：项目版本增改删 ====================

@when("我以项目管理员身份新增一个版本")
def _when_create_version(api, ctx):
    name = f"VER_{uuid.uuid4().hex[:8]}"
    ctx["version_name"] = name
    ctx["create_version_resp"] = api.create_version(
        ctx["admin"]["token"], ctx["project"]["id"], name, STATUS_UNRELEASED, 1
    )


@then("版本列表应包含该版本且状态为 unreleased")
def _then_version_created(api, ctx):
    resp = ctx["create_version_resp"]
    assert resp.status_code == 201, f"新增版本应返回 201，实际 {resp.status_code}：{resp.text[:200]}"
    created = _body(resp) or {}
    assert created.get("name") == ctx["version_name"], f"新增版本名称不一致：{created}"
    assert created.get("status") == STATUS_UNRELEASED, f"新增版本默认状态应为 unreleased：{created}"
    ctx["version_id"] = created.get("id")
    assert ctx["version_id"], f"新增版本响应缺少 id：{created}"
    versions = _versions_by_id(api, ctx)
    matched = [v for v in versions if v.get("id") == ctx["version_id"]]
    assert matched, f"版本列表未包含刚新增的版本：{ctx['version_id']} in {versions}"
    assert matched[0].get("name") == ctx["version_name"], f"版本列表名称不一致：{matched[0]}"


@when("我更新该版本的名称与状态")
def _when_update_version(api, ctx):
    new_name = f"VER_{uuid.uuid4().hex[:8]}"
    ctx["updated_version_name"] = new_name
    ctx["update_version_resp"] = api.update_version(
        ctx["admin"]["token"], ctx["project"]["id"], ctx["version_id"],
        {"name": new_name, "status": STATUS_RELEASED, "sortOrder": 5},
    )


@then("更新响应中的名称与状态应为新值")
def _then_version_updated(ctx):
    resp = ctx["update_version_resp"]
    assert resp.status_code == 200, f"编辑版本应返回 200，实际 {resp.status_code}：{resp.text[:200]}"
    body = _body(resp) or {}
    assert body.get("name") == ctx["updated_version_name"], f"编辑后版本名称未生效：{body}"
    assert body.get("status") == STATUS_RELEASED, f"编辑后版本状态未生效：{body}"


@then("版本列表中该版本也已更新")
def _then_version_update_persisted(api, ctx):
    versions = _versions_by_id(api, ctx)
    matched = [v for v in versions if v.get("id") == ctx["version_id"]]
    assert matched, f"版本列表中找不到被编辑的版本：{ctx['version_id']}"
    assert matched[0].get("name") == ctx["updated_version_name"], f"版本列表名称未更新：{matched[0]}"
    assert matched[0].get("status") == STATUS_RELEASED, f"版本列表状态未更新：{matched[0]}"


@when("我删除该版本")
def _when_delete_version(api, ctx):
    ctx["delete_version_resp"] = api.delete_version(
        ctx["admin"]["token"], ctx["project"]["id"], ctx["version_id"]
    )


@then("版本列表中不再包含该版本")
def _then_version_deleted(api, ctx):
    resp = ctx["delete_version_resp"]
    assert resp.status_code == 200, f"删除版本应返回 200，实际 {resp.status_code}：{resp.text[:200]}"
    versions = _versions_by_id(api, ctx)
    assert all(v.get("id") != ctx["version_id"] for v in versions), (
        f"被删除的版本仍在列表中：{ctx['version_id']} in {versions}"
    )


# ==================== When / Then：非管理员不能新增版本 ====================

@when("该只读成员尝试新增项目版本")
def _when_reader_creates_version(api, ctx):
    name = f"VER_DENY_{uuid.uuid4().hex[:8]}"
    ctx["denied_version_name"] = name
    ctx["denied_version_resp"] = api.create_version(
        ctx["reader_member"]["token"], ctx["project"]["id"], name
    )


@then("接口返回 403 且该版本未被创建")
def _then_reader_create_forbidden(api, ctx):
    resp = ctx["denied_version_resp"]
    assert resp.status_code == 403, f"非项目管理员新增版本应返回 403，实际 {resp.status_code}：{resp.text[:200]}"
    versions = _versions_by_id(api, ctx)
    assert all(v.get("name") != ctx["denied_version_name"] for v in versions), (
        f"越权创建版本不应落库：{ctx['denied_version_name']} in {versions}"
    )


# ==================== When / Then：成员与项目角色 ====================

@when("项目管理员把该用户加入项目并授予 reader 角色")
def _when_add_member(api, ctx):
    ctx["add_member_resp"] = api.add_member(
        ctx["admin"]["token"], ctx["project"]["id"], ctx["other"]["userId"], READER_ROLE
    )


@then("成员列表应包含该用户且角色包含 reader")
def _then_member_added(api, ctx):
    resp = ctx["add_member_resp"]
    assert resp.status_code == 200, f"添加成员应返回 200，实际 {resp.status_code}：{resp.text[:200]}"
    body = _body(resp) or {}
    assert body.get("message") == "添加成功", f"添加成员提示异常：{body}"
    assert body.get("role") == READER_ROLE, f"添加成员角色异常：{body}"
    members = _members(api, ctx)
    target = _find_member(members, ctx["other"]["userId"])
    assert target is not None, f"成员列表缺少新成员：{members}"
    assert READER_ROLE in (target.get("roles") or []), f"新成员角色应包含 reader：{target}"


@when("项目管理员把该用户的角色改为 manager")
def _when_update_member_roles(api, ctx):
    ctx["update_member_roles_resp"] = api.update_member_roles(
        ctx["admin"]["token"], ctx["project"]["id"], ctx["other"]["userId"], [MANAGER_ROLE]
    )


@then("修改响应中的角色列表应只包含 manager")
def _then_update_roles_resp(ctx):
    resp = ctx["update_member_roles_resp"]
    assert resp.status_code == 200, f"修改成员角色应返回 200，实际 {resp.status_code}：{resp.text[:200]}"
    body = _body(resp) or {}
    assert body.get("userId") == ctx["other"]["userId"], f"修改角色的用户不一致：{body}"
    assert body.get("roles") == [MANAGER_ROLE], f"修改后角色应为 [manager]：{body}"


@then("成员列表中该用户的角色应更新为 manager")
def _then_member_roles_persisted(api, ctx):
    target = _find_member(_members(api, ctx), ctx["other"]["userId"])
    assert target is not None, "成员列表中找不到被修改角色的用户"
    roles = target.get("roles") or []
    assert roles == [MANAGER_ROLE], f"成员角色应为 [manager]：{target}"


@when("项目管理员把该用户从项目移除")
def _when_remove_member(api, ctx):
    ctx["remove_member_resp"] = api.remove_member(
        ctx["admin"]["token"], ctx["project"]["id"], ctx["other"]["userId"]
    )


@then("成员列表中不再包含该用户")
def _then_member_removed(api, ctx):
    resp = ctx["remove_member_resp"]
    assert resp.status_code == 200, f"移除成员应返回 200，实际 {resp.status_code}：{resp.text[:200]}"
    assert (_body(resp) or {}).get("message") == "已从项目移除", f"移除成员提示异常：{resp.text[:200]}"
    members = _members(api, ctx)
    assert _find_member(members, ctx["other"]["userId"]) is None, f"被移除成员仍在列表中：{members}"


# ==================== When / Then：至少保留一名项目级管理员 ====================

@when("项目管理员把自己在该项目的角色改为 reader")
def _when_downgrade_last_admin(api, ctx):
    ctx["downgrade_admin_resp"] = api.update_member_roles(
        ctx["admin"]["token"], ctx["project"]["id"], ctx["admin"]["userId"], [READER_ROLE]
    )


@then("接口返回 422 且提示项目至少需要一名管理员")
def _then_last_admin_guard(ctx):
    resp = ctx["downgrade_admin_resp"]
    assert resp.status_code == 422, f"移走最后一名项目级 admin 应返回 422，实际 {resp.status_code}：{resp.text[:200]}"
    message = (_body(resp) or {}).get("message", "")
    assert "至少需要一名管理员" in message, f"护栏提示不符合预期：{message!r}"


# ==================== When / Then：非成员不泄露项目存在性 ====================

@when("非成员用户尝试访问该项目的详情、成员列表与加人接口")
def _when_outsider_access(api, ctx):
    token = ctx["outsider"]["token"]
    project_id = ctx["project"]["id"]
    ctx["outsider_detail_resp"] = api.project_detail(token, project_id)
    ctx["outsider_members_resp"] = api.list_members(token, project_id)
    ctx["outsider_add_member_resp"] = api.add_member(
        token, project_id, ctx["outsider"]["userId"], ADMIN_ROLE
    )
    ctx["outsider_my_projects_resp"] = api.my_projects(token)


@then("项目详情接口返回 404 且响应体为空")
def _then_outsider_detail_not_found(ctx):
    resp = ctx["outsider_detail_resp"]
    assert resp.status_code == 404, f"非成员访问项目详情应返回 404，实际 {resp.status_code}：{resp.text[:200]}"
    assert resp.text.strip() == "", f"404 响应不应带任何项目信息，实际：{resp.text[:200]}"


@then("成员列表接口返回 200 且为空列表")
def _then_outsider_members_empty(ctx):
    resp = ctx["outsider_members_resp"]
    assert resp.status_code == 200, f"非成员查询成员列表应返回 200，实际 {resp.status_code}：{resp.text[:200]}"
    payload = _body(resp)
    assert payload == [], f"非成员不应看到任何成员信息，实际：{payload}"


@then("加人接口返回 404")
def _then_outsider_add_member_not_found(ctx):
    resp = ctx["outsider_add_member_resp"]
    assert resp.status_code == 404, f"非成员调用加人接口应返回 404，实际 {resp.status_code}：{resp.text[:200]}"


@then("非成员用户的「我参与的项目」列表中不含该项目")
def _then_outsider_mine_excludes_project(ctx):
    resp = ctx["outsider_my_projects_resp"]
    assert resp.status_code == 200, f"非成员查询我的项目应返回 200，实际 {resp.status_code}"
    payload = _body(resp)
    assert isinstance(payload, list), f"我的项目列表应为数组：{payload}"
    ids = [item.get("id") for item in payload]
    assert ctx["project"]["id"] not in ids, f"非成员的项目列表不应包含目标项目：{ids}"