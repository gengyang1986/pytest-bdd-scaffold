"""项目代码仓管理 BDD 步骤（pytest-bdd + requests）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/ProjectRepoController.java
  src/main/java/com/lambdatest/app/repo/ProjectRepoService.java
  src/main/java/com/lambdatest/app/repo/RepoAccessGuard.java
  src/main/java/com/lambdatest/app/repo/JgitCloneService.java
  openspec/specs/project-repo/spec.md

接口：
  GET    /api/projects/{projectId}/repos            成员可读；非成员 404
  POST   /api/projects/{projectId}/repos            项目管理员；201；创建后自动触发首次 clone（状态 pending → cloning → ready|failed）
  PUT    /api/projects/{projectId}/repos/{repoId}   项目管理员；编辑 role / framework / pushBranch / aiPathPrefix
  DELETE /api/projects/{projectId}/repos/{repoId}   项目管理员；204；软删 + 清理工作副本；普通成员 403
  响应脱敏：不出 credential 明文，列表只回 hasCredential / hasToken / authUsername

鉴权：请求头 satoken: <access_token>；登录走 POST /api/auth/login（application/x-protobuf）。

环境变量（全部由环境管理提供，代码里不写默认地址/账号/密钥）：
  UI_BASE_URL 或 BASE_URL / API_BASE_URL        被测服务地址（utils.env 解析，最终指向 /api）
  REPO_TEST_PROJECT_ID                          被测项目 id（必填）
  REPO_ADMIN_USERNAME / REPO_ADMIN_PASSWORD     该项目管理员账号（必填）
  REPO_MEMBER_USERNAME / REPO_MEMBER_PASSWORD   该项目普通成员（manager/reader，非 admin；非成员/越权场景用）
  REPO_TEST_CLONE_URL                           通过白名单校验的 git 地址（可选；缺省复用项目内已有仓库 URL）
  REPO_TEST_HTTP_USERNAME / REPO_TEST_HTTP_TOKEN  HTTPS 令牌认证可选真实值（缺省用随机值，只验证脱敏）
  REPO_TEST_FRAMEWORK / REPO_TEST_PUSH_BRANCH / REPO_TEST_AI_PATH_PREFIX  编辑场景的覆盖值（可选）
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env as env_config
from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

# 基于当前文件位置解析 feature 路径，避免工作目录不同导致的 FileNotFoundError
FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "project-repo-management.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
JSON_CONTENT_TYPE = "application/json"
PENDING_STATUS = "pending"
# JgitCloneService 的状态机：pending → cloning → ready | failed（已 clone 的更新为 pulling）
LIFECYCLE_STATUSES = {"cloning", "pulling", "ready", "failed"}
# 不允许出现在任何响应里的凭据字段（小写比较；hasToken 之类不属于此集合）
CREDENTIAL_KEYS = {"credential", "token", "privatekey", "private_key", "passphrase", "password"}
POLL_INTERVAL_SECONDS = 2


class RepoApi:
    """项目代码仓接口的最小客户端：请求头 satoken 携带登录令牌。"""

    def __init__(self, base_url: str) -> None:
        self.client = ApiClient(base_url)

    @staticmethod
    def _json_headers(token: str | None) -> dict:
        headers = {"Accept": "application/json", "Content-Type": JSON_CONTENT_TYPE}
        if token:
            headers["satoken"] = token
        return headers

    def login(self, username: str, password: str) -> str:
        """LoginRequest{1:username, 2:password} → AuthResponse.tokens.access_token"""
        payload = pb.encode_message({1: username, 2: password})
        resp = self.client.post(
            "/auth/login",
            data=payload,
            headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
        )
        assert resp.status_code == 200, (
            f"登录失败：status={resp.status_code}；请检查 REPO_*_USERNAME / REPO_*_PASSWORD 是否有效"
        )
        token = pb.parse_auth_response(resp.content)["tokens"]["access_token"]
        assert token, "登录响应中没有 access_token"
        return token

    def list_repos(self, project_id: int, token: str | None):
        return self.client.get(f"/projects/{project_id}/repos", headers=self._json_headers(token))

    def get_repo(self, project_id: int, repo_id: int, token: str | None):
        return self.client.get(f"/projects/{project_id}/repos/{repo_id}", headers=self._json_headers(token))

    def create_repo(self, project_id: int, body: dict, token: str | None):
        return self.client.post(f"/projects/{project_id}/repos", json=body, headers=self._json_headers(token))

    def update_repo(self, project_id: int, repo_id: int, body: dict, token: str | None):
        return self.client.put(
            f"/projects/{project_id}/repos/{repo_id}", json=body, headers=self._json_headers(token)
        )

    def delete_repo(self, project_id: int, repo_id: int, token: str | None):
        return self.client.delete(f"/projects/{project_id}/repos/{repo_id}", headers=self._json_headers(token))


# ==================== fixtures ====================


@pytest.fixture(scope="session")
def api() -> RepoApi:
    try:
        base_url = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    return RepoApi(base_url)


@pytest.fixture(scope="session")
def project_id() -> int:
    raw = env_config.get("REPO_TEST_PROJECT_ID")
    if not raw:
        pytest.skip("缺少环境变量 REPO_TEST_PROJECT_ID：请在环境管理中配置被测项目 id")
    try:
        return int(raw)
    except ValueError:
        pytest.skip(f"REPO_TEST_PROJECT_ID 不是合法整数：{raw!r}")


@pytest.fixture(scope="session")
def admin_token(api: RepoApi) -> str:
    username = env_config.get("REPO_ADMIN_USERNAME")
    password = env_config.get("REPO_ADMIN_PASSWORD")
    if not username or not password:
        pytest.skip("缺少环境变量 REPO_ADMIN_USERNAME / REPO_ADMIN_PASSWORD（项目管理员账号）")
    return api.login(username, password)


@pytest.fixture(scope="session")
def member_token(api: RepoApi) -> str:
    username = env_config.get("REPO_MEMBER_USERNAME")
    password = env_config.get("REPO_MEMBER_PASSWORD")
    if not username or not password:
        pytest.skip("缺少环境变量 REPO_MEMBER_USERNAME / REPO_MEMBER_PASSWORD（项目内非 admin 成员）")
    return api.login(username, password)


@pytest.fixture
def ctx(api: RepoApi, project_id: int, admin_token: str) -> dict:
    """场景内共享数据；场景结束后用管理员身份清理本场景新建的代码仓。"""
    data: dict = {"project_id": project_id, "admin_token": admin_token}
    yield data
    for repo_id in list(data.get("created_repo_ids", [])):
        try:
            api.delete_repo(project_id, repo_id, admin_token)
        except Exception:  # noqa: BLE001 - 清理失败不影响用例结论
            pass


# ==================== helpers ====================


def _clone_timeout_seconds() -> int:
    raw = env_config.get("REPO_CLONE_STATUS_TIMEOUT")
    try:
        return int(raw) if raw else 30
    except (TypeError, ValueError):
        return 30


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return None


def _exposed_credential_keys(row: dict) -> set:
    return {key for key in row if str(key).lower() in CREDENTIAL_KEYS}


def _find_row(rows, repo_id) -> dict | None:
    for row in rows or []:
        if str(row.get("id")) == str(repo_id):
            return row
    return None


def _clone_url(api: RepoApi, project_id: int, token: str) -> str:
    """取一个能通过 SSRF 白名单校验的仓库地址：优先环境变量，其次复用项目内已有仓库的 URL。"""
    value = env_config.get("REPO_TEST_CLONE_URL")
    if value:
        return value
    resp = api.list_repos(project_id, token)
    if resp.status_code == 200:
        for row in _json(resp) or []:
            url = row.get("url")
            if url:
                return url
    pytest.skip(
        "缺少 REPO_TEST_CLONE_URL，且项目内没有可复用 URL 的代码仓："
        "无法构造通过白名单校验的仓库地址（SsrfGuard 白名单为空时全部拒绝）"
    )


def _create_repo(ctx: dict, api: RepoApi, *, role: str, auth_type: str, extra: dict | None = None):
    suffix = uuid.uuid4().hex[:10]
    body = {
        "name": f"qa-repo-{suffix}",
        "url": _clone_url(api, ctx["project_id"], ctx["admin_token"]),
        "authType": auth_type,
        "role": role,
    }
    if extra:
        body.update(extra)
    resp = api.create_repo(ctx["project_id"], body, ctx["admin_token"])
    ctx["create_request"] = body
    ctx["create_response_status"] = resp.status_code
    ctx["create_response_text"] = resp.text
    if resp.status_code != 201:
        pytest.fail(f"新增代码仓失败：期望 201，实际 {resp.status_code}；响应：{resp.text[:500]}")
    row = _json(resp) or {}
    assert row.get("id"), f"新增代码仓响应缺少 id：{row}"
    ctx["repo"] = row
    ctx.setdefault("created_repo_ids", []).append(row["id"])
    return resp


# ==================== Given ====================


@given("项目管理员已新增一个源码代码仓")
def _given_source_repo(ctx: dict, api: RepoApi) -> None:
    _create_repo(ctx, api, role="source", auth_type="none")


@given("项目管理员已新增一个使用 HTTPS 令牌认证的代码仓")
def _given_https_token_repo(ctx: dict, api: RepoApi) -> None:
    # 允许用环境变量注入真实凭据；缺省用随机值（只用于验证「不外泄」，不是真实密钥）
    username = env_config.get("REPO_TEST_HTTP_USERNAME") or f"qa-{uuid.uuid4().hex[:8]}"
    token = env_config.get("REPO_TEST_HTTP_TOKEN") or f"qa-token-{uuid.uuid4().hex[:16]}"
    ctx["credential_username"] = username
    ctx["credential_token"] = token
    _create_repo(
        ctx,
        api,
        role="source",
        auth_type="https-token",
        extra={"username": username, "token": token},
    )


@given("项目存在一个非管理员的项目成员")
def _given_non_admin_member(ctx: dict, member_token: str) -> None:
    ctx["member_token"] = member_token


# ==================== When ====================


@when("项目管理员在项目下新增一个源码代码仓")
def _when_admin_create_source_repo(ctx: dict, api: RepoApi) -> None:
    _create_repo(ctx, api, role="source", auth_type="none")


@when("项目管理员查询项目的代码仓列表")
def _when_admin_list_repos(ctx: dict, api: RepoApi) -> None:
    resp = api.list_repos(ctx["project_id"], ctx["admin_token"])
    ctx["list_status"] = resp.status_code
    ctx["list_text"] = resp.text
    ctx["list_rows"] = _json(resp) if resp.status_code == 200 else []


@when("项目管理员把该代码仓编辑为测试仓并设置框架、推送分支与读取代码路径前缀")
def _when_admin_edit_repo_to_test(ctx: dict, api: RepoApi) -> None:
    suffix = uuid.uuid4().hex[:8]
    body = {
        "role": "test",
        "framework": env_config.get("REPO_TEST_FRAMEWORK") or "pytest-bdd",
        "pushBranch": env_config.get("REPO_TEST_PUSH_BRANCH") or f"qa-{suffix}",
        "aiPathPrefix": env_config.get("REPO_TEST_AI_PATH_PREFIX") or f"qa/{suffix}",
    }
    resp = api.update_repo(ctx["project_id"], ctx["repo"]["id"], body, ctx["admin_token"])
    if resp.status_code == 409:
        pytest.skip(
            "该环境项目已存在 role=test 的代码仓（一个项目只能有一个测试代码仓），"
            "无法再建测试仓做编辑校验；请改用干净项目或调整 REPO_TEST_PROJECT_ID"
        )
    ctx["update_request"] = body
    ctx["update_status"] = resp.status_code
    ctx["update_text"] = resp.text
    ctx["update_repo"] = _json(resp) if resp.status_code == 200 else None


@when("项目管理员删除该代码仓")
def _when_admin_delete_repo(ctx: dict, api: RepoApi) -> None:
    repo_id = ctx["repo"]["id"]
    resp = api.delete_repo(ctx["project_id"], repo_id, ctx["admin_token"])
    ctx["delete_status"] = resp.status_code
    if resp.status_code == 204 and repo_id in ctx.get("created_repo_ids", []):
        ctx["created_repo_ids"].remove(repo_id)


@when("该非管理员成员查询项目代码仓列表并尝试删除该代码仓")
def _when_member_list_then_delete(ctx: dict, api: RepoApi) -> None:
    token = ctx["member_token"]
    list_resp = api.list_repos(ctx["project_id"], token)
    ctx["member_list_status"] = list_resp.status_code
    ctx["member_list_rows"] = _json(list_resp) if list_resp.status_code == 200 else []

    repo_id = ctx["repo"]["id"]
    delete_resp = api.delete_repo(ctx["project_id"], repo_id, token)
    ctx["member_delete_status"] = delete_resp.status_code
    ctx["member_delete_text"] = delete_resp.text
    if delete_resp.status_code == 204 and repo_id in ctx.get("created_repo_ids", []):
        # 环境里配置的「成员」其实是项目管理员：已删掉，记为待清理状态
        ctx["created_repo_ids"].remove(repo_id)


# ==================== Then ====================


@then(parsers.parse("新增代码仓响应状态码为 {expected:d}"))
def _then_create_status(ctx: dict, expected: int) -> None:
    actual = ctx.get("create_response_status")
    assert actual == expected, f"期望状态码 {expected}，实际 {actual}；响应：{ctx.get('create_response_text', '')[:500]}"


@then("新增代码仓响应回显名称与地址且不含任何凭据字段")
def _then_create_echo_without_credential(ctx: dict) -> None:
    row = ctx["repo"]
    request = ctx["create_request"]
    assert row.get("name") == request["name"], f"名称未正确回显：{row.get('name')!r} != {request['name']!r}"
    assert row.get("url") == request["url"], f"地址未正确回显：{row.get('url')!r} != {request['url']!r}"
    assert row.get("role") == "source", f"仓库角色应为 source，实际 {row.get('role')!r}"
    leaked = _exposed_credential_keys(row)
    assert not leaked, f"新增响应不应包含凭据字段，实际包含：{sorted(leaked)}"


@then("代码仓在超时时间内离开待克隆状态并呈现克隆生命周期状态")
def _then_clone_triggered(ctx: dict, api: RepoApi) -> None:
    repo_id = ctx["repo"]["id"]
    deadline = time.time() + _clone_timeout_seconds()
    last_status = None
    while time.time() < deadline:
        resp = api.get_repo(ctx["project_id"], repo_id, ctx["admin_token"])
        if resp.status_code == 200:
            row = _json(resp) or {}
            last_status = str(row.get("status") or "").lower()
            if last_status in LIFECYCLE_STATUSES:
                ctx["repo_status_row"] = row
                return
        time.sleep(POLL_INTERVAL_SECONDS)
    pytest.fail(
        f"新增后 {_clone_timeout_seconds()}s 内代码仓仍未进入克隆生命周期（首次 clone 未自动触发）："
        f"最后一次状态={last_status!r}（期望之一：{sorted(LIFECYCLE_STATUSES)}）"
    )


@then(parsers.parse("列表响应状态码为 {expected:d}"))
def _then_list_status(ctx: dict, expected: int) -> None:
    actual = ctx.get("list_status")
    assert actual == expected, f"期望状态码 {expected}，实际 {actual}；响应：{ctx.get('list_text', '')[:500]}"


@then("列表中该代码仓暴露的凭据信息只有是否配置密钥与用户名")
def _then_list_credential_metadata_only(ctx: dict) -> None:
    row = _find_row(ctx["list_rows"], ctx["repo"]["id"])
    assert row is not None, f"列表里没有刚创建的代码仓 id={ctx['repo']['id']}：{ctx['list_rows']}"
    assert row.get("hasCredential") is True, f"已配置凭据的仓库 hasCredential 应为 true：{row}"
    assert row.get("hasToken") is True, f"HTTPS 令牌认证的仓库 hasToken 应为 true：{row}"
    assert row.get("authType") == "https-token", f"authType 回显异常：{row.get('authType')!r}"
    assert row.get("authUsername") == ctx["credential_username"], (
        f"authUsername 应为配置的用户名，实际 {row.get('authUsername')!r}"
    )
    leaked = _exposed_credential_keys(row)
    assert not leaked, f"列表项不应包含凭据字段，实际包含：{sorted(leaked)}"


@then("列表响应中不出现凭据明文")
def _then_no_plaintext_credential(ctx: dict) -> None:
    text = ctx.get("list_text") or ""
    token = ctx.get("credential_token")
    assert token not in text, "列表响应中出现了凭据明文（token）"
    for marker in ("privateKey", "BEGIN OPENSSH PRIVATE KEY", "BEGIN RSA PRIVATE KEY"):
        assert marker not in text, f"列表响应中出现了私钥相关明文标记：{marker}"


@then(parsers.parse("编辑响应状态码为 {expected:d}"))
def _then_update_status(ctx: dict, expected: int) -> None:
    actual = ctx.get("update_status")
    assert actual == expected, f"期望状态码 {expected}，实际 {actual}；响应：{ctx.get('update_text', '')[:500]}"


@then("编辑后的代码仓角色框架推送分支与路径前缀均已更新")
def _then_update_persisted(ctx: dict, api: RepoApi) -> None:
    request = ctx["update_request"]
    resp = api.get_repo(ctx["project_id"], ctx["repo"]["id"], ctx["admin_token"])
    assert resp.status_code == 200, f"回读代码仓详情期望 200，实际 {resp.status_code}；响应：{resp.text[:300]}"
    row = _json(resp) or {}
    assert row.get("role") == "test", f"角色未更新为 test，实际 {row.get('role')!r}"
    assert row.get("framework") == request["framework"], (
        f"BDD 框架未更新：期望 {request['framework']!r}，实际 {row.get('framework')!r}"
    )
    assert row.get("pushBranch") == request["pushBranch"], (
        f"推送分支未更新：期望 {request['pushBranch']!r}，实际 {row.get('pushBranch')!r}"
    )
    assert row.get("aiPathPrefix") == request["aiPathPrefix"], (
        f"读取代码路径前缀未更新：期望 {request['aiPathPrefix']!r}，实际 {row.get('aiPathPrefix')!r}"
    )
    leaked = _exposed_credential_keys(row)
    assert not leaked, f"编辑响应/详情不应包含凭据字段，实际包含：{sorted(leaked)}"


@then(parsers.parse("删除代码仓响应状态码为 {expected:d}"))
def _then_delete_status(ctx: dict, expected: int) -> None:
    actual = ctx.get("delete_status")
    assert actual == expected, f"期望状态码 {expected}，实际 {actual}"


@then("该代码仓不再出现在项目代码仓列表中")
def _then_deleted_repo_absent(ctx: dict, api: RepoApi) -> None:
    repo_id = ctx["repo"]["id"]
    resp = api.list_repos(ctx["project_id"], ctx["admin_token"])
    assert resp.status_code == 200, f"查询列表期望 200，实际 {resp.status_code}；响应：{resp.text[:300]}"
    rows = _json(resp) or []
    assert _find_row(rows, repo_id) is None, f"已删除（软删）的代码仓仍出现在列表中：id={repo_id}"

    single = api.get_repo(ctx["project_id"], repo_id, ctx["admin_token"])
    assert single.status_code == 404, (
        f"已删除代码仓的详情接口应返回 404（软删后不可见），实际 {single.status_code}"
    )


@then("该成员查询代码仓列表成功")
def _then_member_can_read(ctx: dict) -> None:
    status = ctx.get("member_list_status")
    assert status == 200, f"项目成员读取代码仓列表应成功（200），实际 {status}"
    row = _find_row(ctx.get("member_list_rows"), ctx["repo"]["id"])
    assert row is not None, f"成员读到列表但没有该代码仓：id={ctx['repo']['id']}"


@then("该成员删除代码仓被拒绝为 403")
def _then_member_delete_forbidden(ctx: dict) -> None:
    status = ctx.get("member_delete_status")
    assert status == 403, (
        f"普通成员（manager/reader）删除代码仓应被拒绝为 403（需要项目管理员），实际 {status}；"
        f"若为 204 说明 REPO_MEMBER_USERNAME 配成项目管理员，请换成非 admin 成员。响应：{ctx.get('member_delete_text', '')[:300]}"
    )


@then("该代码仓仍然可以通过项目管理员读到")
def _then_repo_still_readable_by_admin(ctx: dict, api: RepoApi) -> None:
    repo_id = ctx["repo"]["id"]
    resp = api.get_repo(ctx["project_id"], repo_id, ctx["admin_token"])
    assert resp.status_code == 200, (
        f"成员删除被拒后代码仓应仍存在（管理员读取 200），实际 {resp.status_code}；响应：{resp.text[:300]}"
    )
    row = _json(resp) or {}
    assert str(row.get("id")) == str(repo_id), f"读到的代码仓与预期不一致：{row.get('id')!r} != {repo_id!r}"