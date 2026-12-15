"""代码仓浏览 + 测试仓「上传即提交」BDD 步骤（pytest-bdd + api.client.ApiClient）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/RepoBrowserController.java
    GET /api/projects/{projectId}/repos/{repoId}/tree?ref=&path=   → {path, entries:[{name,path,type}]}
    GET /api/projects/{projectId}/repos/{repoId}/blob?ref=&path=   → {path,name,size,type,content,truncated}
  src/main/java/com/lambdatest/app/controller/RepoFileCommitController.java
    POST /api/projects/{projectId}/repos/{repoId}/commits（multipart：files 的 filename 即目标相对路径，
    confirmSensitive、message）→ {ok,noChange,branch,conflicts,error} 或
    {requiresConfirmation:true, sensitive:[...], message}；role!=test 时 400
  src/main/java/com/lambdatest/app/repo/CodeEgressGuard.java   → 敏感文件名黑名单（内置默认 .env / id_rsa / *.pem）
  src/main/java/com/lambdatest/app/repo/TestRepoCommitService.java → push_branch 为空时回落 ai-gen

约定：地址、账号、项目 id 全部来自环境管理（环境变量），代码里不写默认 URL / 账号 / Token / 数据行值。
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from api.client import ApiClient
from support import env
from utils import protobuf_min as pb

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
TOKEN_HEADER = "satoken"
# TestRepoCommitService.DEFAULT_PUSH_BRANCH：仓库未配置 pushBranch 时的稳定回落名
DEFAULT_PUSH_BRANCH = "ai-gen"
# CodeEgressGuard 内置默认规则命中的文件名（用于构造敏感文件上传）
SENSITIVE_UPLOADS = (".env", "id_rsa", "private.pem")

FEATURE_FILE = (
    Path(__file__).resolve().parent.parent
    / "features"
    / "repo_browsing_and_test_repo_commit.feature"
)
if not FEATURE_FILE.is_file():  # 兼容文件名被规范化的情况
    candidates = sorted((Path(__file__).resolve().parent.parent / "features").glob("*repo_browsing*.feature"))
    assert candidates, f"缺少 feature 文件：{FEATURE_FILE}"
    FEATURE_FILE = candidates[0]
scenarios(str(FEATURE_FILE))


# ==================== 环境与客户端 ====================

def _service_base_url() -> str:
    raw = (env.get("API_BASE_URL") or env.get("UI_BASE_URL") or env.get("BASE_URL") or "").rstrip("/")
    if not raw:
        pytest.skip("缺少 BASE_URL / API_BASE_URL：请在环境管理里配置被测服务接口地址")
    return raw if raw.endswith("/api") else f"{raw}/api"


def _login(client: ApiClient) -> str:
    """优先用环境提供的 Token；否则用环境账号走 /auth/login（protobuf）取 satoken。"""
    token = env.get("API_TOKEN")
    if token:
        return token
    username = env.get("API_USERNAME")
    password = env.get("API_PASSWORD")
    if not (username and password):
        pytest.skip("缺少 API_TOKEN 或 API_USERNAME/API_PASSWORD：请配置有项目管理者权限的账号")
    resp = client.post(
        "/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
    )
    assert resp.status_code == 200, f"前置登录失败：status={resp.status_code}"
    access_token = pb.parse_auth_response(resp.content)["tokens"]["access_token"]
    assert access_token, "登录响应里没有 access_token"
    return access_token


@pytest.fixture(scope="session")
def api():
    client = ApiClient(base_url=_service_base_url())
    client.session.headers.update({TOKEN_HEADER: _login(client), "Accept": "application/json"})
    return client


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


# ==================== 内部工具 ====================

def _json(resp):
    try:
        return resp.json() or {}
    except ValueError:
        return {}


def _repos(api: ApiClient, project_id: int):
    resp = api.get(f"/projects/{project_id}/repos")
    assert resp.status_code == 200, f"读取项目 {project_id} 的代码仓列表失败：{resp.status_code} {resp.text[:200]}"
    body = _json(resp)
    assert isinstance(body, list), f"代码仓列表响应不是数组：{body}"
    return body


def _project_id(api: ApiClient, ctx: dict) -> int:
    cached = getattr(api, "_bdd_project_id", None)
    if cached:
        ctx["project_id"] = cached
        return cached
    configured = env.get("PROJECT_ID")
    if configured:
        try:
            ctx["project_id"] = int(configured)
        except ValueError:
            pytest.fail(f"环境变量 PROJECT_ID 不是合法数字：{configured!r}")
        api._bdd_project_id = ctx["project_id"]
        return ctx["project_id"]
    resp = api.get("/test-projects")
    assert resp.status_code == 200, f"读取项目列表失败：{resp.status_code} {resp.text[:200]}"
    for project in _json(resp):
        pid = project.get("id")
        if pid is None:
            continue
        try:
            repos = _repos(api, pid)
        except AssertionError:
            continue
        if any(r.get("role") == "test" and r.get("status") == "ready" for r in repos):
            ctx["project_id"] = pid
            api._bdd_project_id = pid
            return pid
    pytest.skip("环境里没有包含就绪测试仓的项目：请在环境管理里配置 PROJECT_ID")


def _pick_repo(api: ApiClient, ctx: dict, want_test: bool) -> dict:
    pid = _project_id(api, ctx)
    repos = _repos(api, pid)
    for repo in repos:
        is_test = repo.get("role") == "test"
        if is_test == want_test and repo.get("status") == "ready":
            ctx["project_id"] = pid
            ctx["repo_id"] = repo.get("id")
            ctx["repo"] = repo
            ctx["push_branch"] = _push_branch(repo)
            return repo
    kind = "测试仓（role=test）" if want_test else "非测试仓（role!=test）"
    pytest.fail(f"项目 {pid} 下没有就绪的{kind}：请确认环境里存在 status=ready 的对应仓库")


def _push_branch(repo: dict) -> str:
    return (repo.get("pushBranch") or env.get("PUSH_BRANCH") or DEFAULT_PUSH_BRANCH).strip()


def _tree(api: ApiClient, ctx: dict, path: str = "", ref: str = ""):
    return api.get(
        f"/projects/{ctx['project_id']}/repos/{ctx['repo_id']}/tree",
        params={"ref": ref or "", "path": path or ""},
    )


def _first_file_path(api: ApiClient, ctx: dict, entries, depth: int = 2):
    """目录树懒加载：先在当前层找文件，找不到再下钻若干层目录。"""
    for entry in entries or []:
        if entry.get("type") == "file":
            return entry.get("path")
    if depth <= 0:
        return None
    for entry in (entries or [])[:5]:
        if entry.get("type") != "dir":
            continue
        resp = _tree(api, ctx, entry.get("path") or "")
        if resp.status_code != 200:
            continue
        found = _first_file_path(api, ctx, _json(resp).get("entries"), depth - 1)
        if found:
            return found
    return None


def _tree_has_file(api: ApiClient, ctx: dict, file_path: str) -> bool:
    parent, _, name = file_path.rpartition("/")
    resp = _tree(api, ctx, parent, ref=ctx.get("push_branch") or "")
    if resp.status_code != 200:
        return False
    return any(
        entry.get("name") == name and entry.get("type") == "file"
        for entry in (_json(resp).get("entries") or [])
    )


def _upload(api: ApiClient, ctx: dict, files: dict, confirm: bool):
    """multipart 上传：part 的 filename 就是仓库内目标相对路径（与前端实现一致）。"""
    parts = [("files", (path, content, "application/octet-stream")) for path, content in files.items()]
    data = {"message": f"bdd upload {uuid.uuid4().hex[:8]}"}
    if confirm:
        data["confirmSensitive"] = "true"
    return api.post(
        f"/projects/{ctx['project_id']}/repos/{ctx['repo_id']}/commits",
        files=parts,
        data=data,
        timeout=180,
    )


# ==================== Given ====================

@given("我已登录且目标项目存在一个就绪的非测试仓")
def _given_ready_non_test_repo(api, ctx):
    _pick_repo(api, ctx, want_test=False)


@given("我已登录且目标项目存在一个就绪的测试仓")
def _given_ready_test_repo(api, ctx):
    _pick_repo(api, ctx, want_test=True)


# ==================== When ====================

@when("我请求该仓库根目录的目录树")
def _when_tree_root(api, ctx):
    resp = _tree(api, ctx, path="", ref="")
    ctx["tree_response"] = resp
    ctx["root_entries"] = _json(resp).get("entries") or []
    ctx["file_path"] = _first_file_path(api, ctx, ctx["root_entries"])


@when("我读取目录树中找到的第一个文件内容")
def _when_read_blob(api, ctx):
    path = ctx.get("file_path")
    if not path:
        pytest.skip("仓库根目录两层内没有文件，无法校验文件内容展示")
    ctx["blob_path"] = path
    ctx["blob_response"] = api.get(
        f"/projects/{ctx['project_id']}/repos/{ctx['repo_id']}/blob",
        params={"ref": "", "path": path},
    )


@when("我用唯一的相对路径向该测试仓上传一个文本文件且不声明敏感确认")
def _when_upload_plain_file(api, ctx):
    target = f"qa-bdd-{uuid.uuid4().hex[:10]}/upload.txt"
    ctx["upload_paths"] = [target]
    ctx["commit_response"] = _upload(api, ctx, {target: b"qa upload via bdd\n"}, confirm=False)


@when("我用唯一路径向该测试仓上传命中敏感文件名的文件且不声明敏感确认")
def _when_upload_sensitive_files(api, ctx):
    folder = f"qa-sensitive-{uuid.uuid4().hex[:10]}"
    ctx["upload_folder"] = folder
    ctx["upload_paths"] = [f"{folder}/{name}" for name in SENSITIVE_UPLOADS]
    files = {path: b"placeholder-secret-content\n" for path in ctx["upload_paths"]}
    ctx["commit_response"] = _upload(api, ctx, files, confirm=False)


@when("我上传命中敏感文件名的文件并声明敏感确认")
def _when_upload_sensitive_confirmed(api, ctx):
    target = f"qa-sensitive-confirmed-{uuid.uuid4().hex[:10]}/private.pem"
    ctx["upload_paths"] = [target]
    ctx["commit_response"] = _upload(api, ctx, {target: b"confirmed-secret-content\n"}, confirm=True)


@when("我向该非测试仓上传一个文本文件")
def _when_upload_to_non_test_repo(api, ctx):
    target = f"qa-reject-{uuid.uuid4().hex[:10]}/upload.txt"
    ctx["upload_paths"] = [target]
    ctx["commit_response"] = _upload(api, ctx, {target: b"should be rejected\n"}, confirm=True)


# ==================== Then ====================

@then("目录树响应应返回结构完整的直接子项列表")
def _then_tree_structure(ctx):
    resp = ctx["tree_response"]
    assert resp.status_code == 200, f"期望目录树返回 200，实际 {resp.status_code}：{resp.text[:300]}"
    body = _json(resp)
    assert body.get("path") == "", f"根目录 tree 的 path 应为空串，实际 {body.get('path')!r}"
    entries = body.get("entries")
    assert isinstance(entries, list) and entries, f"根目录条目为空：{body}"
    for entry in entries:
        assert entry.get("name"), f"条目缺少 name：{entry}"
        assert entry.get("type") in ("file", "dir"), f"条目 type 非法：{entry}"
        assert entry.get("path"), f"条目缺少 path：{entry}"
        assert entry.get("path") == entry.get("name"), f"根目录条目 path 应等于 name：{entry}"


@then("文件内容响应应包含可渲染的文本或二进制标识")
def _then_blob_content(ctx):
    resp = ctx["blob_response"]
    expected_path = ctx["blob_path"]
    assert resp.status_code == 200, f"期望 blob 返回 200，实际 {resp.status_code}：{resp.text[:300]}"
    body = _json(resp)
    assert body.get("path") == expected_path, f"blob path 不一致：{body.get('path')!r} != {expected_path!r}"
    assert body.get("name") == expected_path.rsplit("/", 1)[-1], f"blob name 不一致：{body.get('name')!r}"
    assert isinstance(body.get("size"), int) and body["size"] >= 0, f"blob size 非法：{body.get('size')!r}"
    assert body.get("type") in ("text", "markdown", "binary"), f"blob type 非法：{body.get('type')!r}"
    if body["type"] in ("text", "markdown"):
        assert isinstance(body.get("content"), str), f"文本文件应返回 content 字段：{body}"
        assert isinstance(body.get("truncated"), bool), f"文本文件应返回 truncated 标记：{body}"


@then("提交响应应标记提交成功并返回推送分支")
def _then_commit_ok(ctx):
    resp = ctx["commit_response"]
    assert resp.status_code == 200, f"期望提交返回 200，实际 {resp.status_code}：{resp.text[:300]}"
    body = _json(resp)
    assert not body.get("requiresConfirmation"), f"不应再要求敏感确认（请求已带确认）：{body}"
    assert body.get("ok") is True, f"提交未成功：{body}"
    assert body.get("branch"), f"提交响应缺少 branch：{body}"
    ctx["push_branch"] = body["branch"]


@then("该文件应出现在推送分支的目录树中")
def _then_file_pushed(api, ctx):
    for path in ctx["upload_paths"]:
        assert _tree_has_file(api, ctx, path), (
            f"推送分支 {ctx.get('push_branch')!r} 的目录树里找不到已提交文件：{path}"
        )


@then("提交响应应要求确认并列出命中的敏感文件路径")
def _then_requires_confirmation(ctx):
    resp = ctx["commit_response"]
    assert resp.status_code == 200, f"期望返回 200 + 确认清单，实际 {resp.status_code}：{resp.text[:300]}"
    body = _json(resp)
    assert body.get("requiresConfirmation") is True, f"应先返回确认清单而不是直接提交：{body}"
    sensitive = body.get("sensitive")
    assert isinstance(sensitive, list) and sensitive, f"命中清单为空或类型非法：{sensitive!r}"
    assert set(sensitive) == set(ctx["upload_paths"]), (
        f"命中清单与上传路径不一致：{sorted(sensitive)} != {sorted(ctx['upload_paths'])}"
    )
    assert not body.get("branch"), f"未确认时不应返回推送分支（说明已经提交）：{body}"


@then("这些敏感文件不应出现在推送分支中")
def _then_sensitive_not_committed(api, ctx):
    resp = _tree(api, ctx, ctx.get("upload_folder") or "", ref=ctx.get("push_branch") or "")
    if resp.status_code == 404:  # 目录不存在 == 没有提交任何文件
        return
    assert resp.status_code == 200, f"读取推送分支目录树失败：{resp.status_code} {resp.text[:200]}"
    names = {entry.get("name") for entry in (_json(resp).get("entries") or [])}
    leaked = names & set(SENSITIVE_UPLOADS)
    assert not leaked, f"未确认就把敏感文件提交进了推送分支：{sorted(leaked)}"


@then("响应状态码为 400")
def _then_status_code_400(ctx):
    resp = ctx["commit_response"]
    assert resp.status_code == 400, f"期望 400，实际 {resp.status_code}：{resp.text[:300]}"


@then("响应应说明目标仓库不是测试代码仓")
def _then_error_says_not_test_repo(ctx):
    error = str(_json(ctx["commit_response"]).get("error") or "")
    assert "测试" in error and "test" in error.lower(), f"错误提示未说明目标仓库不是测试仓：{error!r}"