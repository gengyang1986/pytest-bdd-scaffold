"""用例目录树 + 用例基线快照的 BDD 步骤（pytest-bdd + api/client.ApiClient）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/TestModuleController.java
    POST   /api/test-modules          新建目录 {projectId,name,parentId?}；同项目同父目录按名称复用（复用同样 201）
    PUT    /api/test-modules/{id}     重命名 {name}；重写自身与整棵子树 path；同级同名 → 409
    DELETE /api/test-modules/{id}     级联软删目录 + 子目录 + 其下用例 → {deletedModules,deletedCases}
  src/main/java/com/lambdatest/app/controller/BaselineController.java
    POST /api/projects/{projectId}/baselines  {name,version?,caseIds?} → 201
    GET  /api/baselines/{id}/cases            快照用例（含 sourceCaseId，按快照顺序）
    POST /api/baselines/{id}/import           {version?} → {imported,skipped}

配置全部取自环境变量，不在代码里写死地址 / 账号 / Token：
  API_BASE_URL（或 UI_BASE_URL / BASE_URL）、TEST_PROJECT_ID、
  API_TOKEN（或 SATOKEN），或 API_USERNAME / API_PASSWORD 登录换取令牌。
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from api.client import ApiClient
from support.env import get
from utils import protobuf_min as pb

# 基于文件位置解析 feature 路径，避免工作目录不同导致 FileNotFoundError
FEATURE_FILE = (
    Path(__file__).resolve().parent.parent / "features" / "test-case-module-and-baseline.feature"
)
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"


# ==================== 环境 / 会话 ====================


def _root_base_url() -> str:
    """后端根地址（去掉结尾的 /api），后续路径统一以 api/... 拼接。"""
    raw = get("API_BASE_URL") or get("UI_BASE_URL") or get("BASE_URL")
    if not raw:
        pytest.skip("缺少 API_BASE_URL（或 UI_BASE_URL / BASE_URL）：请在「环境管理」中配置后端接口根地址")
    root = raw.rstrip("/")
    if root.endswith("/api"):
        root = root[: -len("/api")]
    return root


def _resolve_token(client: ApiClient) -> str:
    token = get("API_TOKEN") or get("SATOKEN")
    if token:
        return token
    username = get("API_USERNAME") or get("TEST_USERNAME")
    password = get("API_PASSWORD") or get("TEST_PASSWORD")
    if not username or not password:
        pytest.skip("缺少登录凭据：请配置 API_TOKEN，或配置 API_USERNAME / API_PASSWORD")
    resp = client.post(
        "api/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
    )
    if resp.status_code != 200:
        pytest.skip(f"登录失败（status={resp.status_code}）：请检查环境中的账号配置")
    return pb.parse_auth_response(resp.content)["tokens"]["access_token"]


@pytest.fixture(scope="session")
def api():
    client = ApiClient(base_url=_root_base_url())
    client.session.headers.update(
        {"satoken": _resolve_token(client), "Accept": "application/json"}
    )
    return client


def _resolve_project_id(client: ApiClient) -> int:
    raw = get("TEST_PROJECT_ID")
    if raw:
        return int(raw)
    resp = client.get("api/test-projects/mine")
    assert resp.status_code == 200, f"读取我的项目失败：{resp.status_code} {_body_text(resp)}"
    projects = resp.json() or []
    if not projects:
        pytest.skip("当前账号不是任何项目的成员：请配置 TEST_PROJECT_ID 或把账号加入项目")
    return int(projects[0]["id"])


@pytest.fixture
def ctx(api):
    """场景内共享数据：项目、创建过的目录 / 用例 / 基线（用于收尾清理）。"""
    data = {
        "projectId": _resolve_project_id(api),
        "moduleIds": [],
        "caseIds": [],
        "baselineIds": [],
    }
    yield data
    _cleanup(api, data)


# ==================== 通用工具 ====================


def _payload(resp) -> dict:
    try:
        return resp.json() or {}
    except ValueError:
        return {}


def _body_text(resp) -> str:
    return (getattr(resp, "text", "") or "")[:500]


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _create_module(api, ctx, name, parent_id=None):
    body = {"projectId": ctx["projectId"], "name": name}
    if parent_id is not None:
        body["parentId"] = parent_id
    resp = api.post("api/test-modules", json=body)
    payload = _payload(resp)
    assert resp.status_code == 201, f"新建目录失败：{resp.status_code} {_body_text(resp)}"
    assert payload.get("id"), f"新建目录响应缺少 id：{payload}"
    ctx["moduleIds"].append(int(payload["id"]))
    return resp


def _create_case(api, ctx, module_id, title, version=None):
    body = {"projectId": ctx["projectId"], "moduleId": module_id, "title": title}
    if version:
        body["version"] = version
    resp = api.post("api/test-cases", json=body)
    payload = _payload(resp)
    assert resp.status_code == 201, f"新建用例失败：{resp.status_code} {_body_text(resp)}"
    assert payload.get("id"), f"新建用例响应缺少 id：{payload}"
    ctx["caseIds"].append(int(payload["id"]))
    return resp


def _list_modules(api, ctx):
    resp = api.get("api/test-modules", params={"projectId": ctx["projectId"]})
    assert resp.status_code == 200, f"读取目录列表失败：{resp.status_code} {_body_text(resp)}"
    return resp.json() or []


def _list_cases(api, ctx, version=None):
    params = {"projectId": ctx["projectId"]}
    if version:
        params["version"] = version
    resp = api.get("api/test-cases", params=params)
    assert resp.status_code == 200, f"读取用例列表失败：{resp.status_code} {_body_text(resp)}"
    return resp.json() or []


def _create_baseline(api, ctx, body):
    return api.post(f"api/projects/{ctx['projectId']}/baselines", json=body)


def _track_baseline(ctx, resp) -> dict:
    payload = _payload(resp)
    assert resp.status_code == 201, (
        f"创建基线失败（写入需项目管理员权限）：{resp.status_code} {_body_text(resp)}"
    )
    assert payload.get("id"), f"创建基线响应缺少 id：{payload}"
    ctx["baselineIds"].append(int(payload["id"]))
    return payload


def _baseline_cases(api, baseline_id):
    resp = api.get(f"api/baselines/{baseline_id}/cases")
    assert resp.status_code == 200, f"读取基线用例失败：{resp.status_code} {_body_text(resp)}"
    return resp.json() or []


def _cleanup(api, data) -> None:
    """尽力清理本次场景产生的数据，避免污染环境（删除失败不掩盖断言结果）。"""
    for baseline_id in reversed(data.get("baselineIds", [])):
        try:
            api.delete(f"api/baselines/{baseline_id}")
        except Exception:  # noqa: BLE001 - 清理失败不影响断言
            pass
    for module_id in reversed(data.get("moduleIds", [])):
        try:
            api.delete(f"api/test-modules/{module_id}")
        except Exception:  # noqa: BLE001
            pass
    for case_id in data.get("caseIds", []):
        try:
            api.delete(f"api/test-cases/{case_id}")
        except Exception:  # noqa: BLE001
            pass


# ==================== Given ====================


@given("我已登录并选定一个可写项目")
def _given_writable_project(api, ctx):
    pid = ctx["projectId"]
    assert isinstance(pid, int) and pid > 0, f"项目 id 非法：{pid}"
    # 读一次目录列表：同时验证登录态与项目成员读权限
    assert isinstance(_list_modules(api, ctx), list)


@given("我在项目根目录下创建了包含两级子目录的目录树")
def _given_two_level_tree(api, ctx):
    root_name = _unique("父目录")
    root_id = int(_payload(_create_module(api, ctx, root_name))["id"])
    child_name = _unique("子目录")
    child_id = int(_payload(_create_module(api, ctx, child_name, parent_id=root_id))["id"])
    grand_name = _unique("孙目录")
    grand_id = int(_payload(_create_module(api, ctx, grand_name, parent_id=child_id))["id"])
    ctx.update(
        rootId=root_id,
        rootName=root_name,
        childId=child_id,
        childName=child_name,
        grandId=grand_id,
        grandName=grand_name,
    )


@given("我在项目根目录下创建了带子目录和用例的目录树")
def _given_tree_with_cases(api, ctx):
    root_name = _unique("待删根目录")
    root_id = int(_payload(_create_module(api, ctx, root_name))["id"])
    child_name = _unique("待删子目录")
    child_id = int(_payload(_create_module(api, ctx, child_name, parent_id=root_id))["id"])
    case_in_child = int(
        _payload(_create_case(api, ctx, child_id, _unique("级联删除用例") + "-子目录"))["id"]
    )
    case_in_root = int(
        _payload(_create_case(api, ctx, root_id, _unique("级联删除用例") + "-根目录"))["id"]
    )
    ctx.update(rootId=root_id, childId=child_id, cascadeCaseIds=[case_in_child, case_in_root])


@given("我在随机版本下创建了两条用例")
def _given_two_cases_in_random_version(api, ctx):
    version = f"ver-{uuid.uuid4().hex[:8]}"
    module_id = int(_payload(_create_module(api, ctx, _unique("基线目录")))["id"])
    ids = [
        int(_payload(_create_case(
            api, ctx, module_id, _unique("版本基线用例") + "-1", version=version))["id"]),
        int(_payload(_create_case(
            api, ctx, module_id, _unique("版本基线用例") + "-2", version=version))["id"]),
    ]
    ctx.update(version=version, versionCaseIds=ids)


@given("我已用随机目录下的两条用例创建基线快照")
def _given_baseline_for_import(api, ctx):
    module_id = int(_payload(_create_module(api, ctx, _unique("导入目录")))["id"])
    titles = [_unique("导入用例") + "-1", _unique("导入用例") + "-2"]
    case_ids = [int(_payload(_create_case(api, ctx, module_id, title))["id"]) for title in titles]
    resp = _create_baseline(api, ctx, {"name": _unique("导入基线"), "caseIds": case_ids})
    payload = _track_baseline(ctx, resp)
    ctx.update(importBaselineId=payload["id"], importTitles=titles, importCaseIds=case_ids)


# ==================== When ====================


@when("我在项目根目录下连续两次新建同名目录")
def _when_create_same_root_module_twice(api, ctx):
    name = _unique("目录复用")
    first = _create_module(api, ctx, name)
    second = _create_module(api, ctx, name)
    ctx.update(moduleName=name, firstModule=first, secondModule=second)


@when("我把该目录树重命名为新的随机名称")
def _when_rename_root(api, ctx):
    new_name = _unique("重命名后")
    resp = api.put(f"api/test-modules/{ctx['rootId']}", json={"name": new_name})
    ctx.update(renameResp=resp, newName=new_name)


@when("我把另一个同级目录重命名为已存在的同名目录")
def _when_rename_sibling_to_existing_name(api, ctx):
    sibling_name = _unique("同级目录")
    sibling_id = int(_payload(_create_module(api, ctx, sibling_name))["id"])
    conflict = api.put(f"api/test-modules/{sibling_id}", json={"name": ctx["newName"]})
    ctx.update(siblingId=sibling_id, siblingName=sibling_name, conflictResp=conflict)


@when("我删除该目录树的根目录")
def _when_delete_root_module(api, ctx):
    ctx["deleteResp"] = api.delete(f"api/test-modules/{ctx['rootId']}")


@when("我按该版本创建基线快照")
def _when_create_version_baseline(api, ctx):
    resp = _create_baseline(api, ctx, {"name": _unique("版本基线"), "version": ctx["version"]})
    ctx["versionBaseline"] = _track_baseline(ctx, resp)


@when("我按这两条用例的 id 作为当前筛选结果创建基线快照")
def _when_create_selection_baseline(api, ctx):
    # 故意用逆序：验证快照「保持给定顺序」（当前筛选结果的展示顺序）
    ids = list(reversed(ctx["versionCaseIds"]))
    resp = _create_baseline(api, ctx, {"name": _unique("筛选基线"), "caseIds": ids})
    ctx["selectionCaseIds"] = ids
    ctx["selectionBaseline"] = _track_baseline(ctx, resp)


@when("我从该基线导入用例到当前项目")
def _when_import_baseline(api, ctx):
    version = f"import-{uuid.uuid4().hex[:8]}"
    resp = api.post(
        f"api/baselines/{ctx['importBaselineId']}/import", json={"version": version}
    )
    ctx.update(importResp=resp, importVersion=version)


@when("我再次从同一基线导入用例")
def _when_import_baseline_again(api, ctx):
    ctx["reimportResp"] = api.post(
        f"api/baselines/{ctx['importBaselineId']}/import", json={"version": ctx["importVersion"]}
    )


# ==================== Then ====================


@then("两次新建都返回 201 且目录 id 相同")
def _then_same_module_id(ctx):
    first, second = ctx["firstModule"], ctx["secondModule"]
    assert first.status_code == 201, f"首次新建目录应 201，实际 {first.status_code}：{_body_text(first)}"
    assert second.status_code == 201, (
        f"重复新建同名目录应复用并返回 201，实际 {second.status_code}：{_body_text(second)}"
    )
    first_id = _payload(first).get("id")
    second_id = _payload(second).get("id")
    assert first_id and first_id == second_id, f"同名目录未复用：{first_id} != {second_id}"


@then("该目录的路径应为根路径加目录名")
def _then_root_module_path(ctx):
    expected = f"/{ctx['moduleName']}"
    for key in ("firstModule", "secondModule"):
        payload = _payload(ctx[key])
        assert payload.get("path") == expected, (
            f"根目录 path 期望 {expected}，实际 {payload.get('path')}"
        )
        assert payload.get("parentId") in (None, ""), f"根目录 parentId 应为空：{payload}"


@then("项目中该同名根目录只保留一条")
def _then_only_one_root_module(api, ctx):
    same = [
        m for m in _list_modules(api, ctx)
        if m.get("name") == ctx["moduleName"] and m.get("parentId") in (None, "")
    ]
    assert len(same) == 1, f"同名根目录应只保留 1 条，实际 {len(same)} 条：{same}"


@then("重命名后根目录的路径应为根路径加新名称")
def _then_renamed_root_path(ctx):
    resp = ctx["renameResp"]
    assert resp.status_code == 200, f"重命名应返回 200，实际 {resp.status_code}：{_body_text(resp)}"
    payload = _payload(resp)
    assert payload.get("name") == ctx["newName"], f"目录名未更新：{payload}"
    expected = f"/{ctx['newName']}"
    assert payload.get("path") == expected, f"根目录 path 期望 {expected}，实际 {payload.get('path')}"


@then("整棵子目录的路径应以新名称的路径为前缀")
def _then_descendant_paths_rewritten(api, ctx):
    modules = {m.get("id"): m for m in _list_modules(api, ctx)}
    prefix = f"/{ctx['newName']}"
    child = modules.get(ctx["childId"])
    grand = modules.get(ctx["grandId"])
    assert child is not None, "重命名后子目录不应消失"
    assert grand is not None, "重命名后孙目录不应消失"
    expected_child = f"{prefix}/{ctx['childName']}"
    expected_grand = f"{expected_child}/{ctx['grandName']}"
    assert child.get("path") == expected_child, (
        f"子目录 path 期望 {expected_child}，实际 {child.get('path')}"
    )
    assert grand.get("path") == expected_grand, (
        f"孙目录 path 期望 {expected_grand}，实际 {grand.get('path')}"
    )


@then("重命名同级重名目录时接口响应状态码为 409")
def _then_conflict_status(ctx):
    resp = ctx["conflictResp"]
    assert resp.status_code == 409, (
        f"同级同名重命名应返回 409，实际 {resp.status_code}：{_body_text(resp)}"
    )


@then("被拒绝的目录保持原来的名称与路径")
def _then_rejected_module_unchanged(api, ctx):
    modules = {m.get("id"): m for m in _list_modules(api, ctx)}
    sibling = modules.get(ctx["siblingId"])
    assert sibling is not None, "被拒绝重命名的目录不应消失"
    assert sibling.get("name") == ctx["siblingName"], f"被拒绝目录名称被改动：{sibling}"
    expected = f"/{ctx['siblingName']}"
    assert sibling.get("path") == expected, (
        f"被拒绝目录 path 期望 {expected}，实际 {sibling.get('path')}"
    )


@then("删除响应应报告删除的目录数与用例数不少于创建数量")
def _then_delete_counts(ctx):
    resp = ctx["deleteResp"]
    assert resp.status_code == 200, f"删除目录应返回 200，实际 {resp.status_code}：{_body_text(resp)}"
    payload = _payload(resp)
    assert payload.get("deletedModules", 0) >= 2, (
        f"应连同子目录一起删除（至少 2 个目录），实际 {payload.get('deletedModules')}：{payload}"
    )
    assert payload.get("deletedCases", 0) >= 2, (
        f"应连同目录下用例一起删除（至少 2 条），实际 {payload.get('deletedCases')}：{payload}"
    )


@then("被删除的目录不应再出现在目录列表中")
def _then_deleted_modules_gone(api, ctx):
    ids = {m.get("id") for m in _list_modules(api, ctx)}
    assert ctx["rootId"] not in ids, f"根目录 {ctx['rootId']} 仍出现在目录列表中"
    assert ctx["childId"] not in ids, f"子目录 {ctx['childId']} 仍出现在目录列表中"


@then("被删除目录下的用例不应再出现在用例列表中")
def _then_deleted_cases_gone(api, ctx):
    ids = {c.get("id") for c in _list_cases(api, ctx)}
    for case_id in ctx["cascadeCaseIds"]:
        assert case_id not in ids, f"用例 {case_id} 应随目录一起被删除"


@then("基线快照的用例数应为 2")
def _then_version_baseline_count(ctx):
    payload = ctx["versionBaseline"]
    assert payload.get("caseCount") == 2, (
        f"按版本创建的快照用例数应为 2，实际 {payload.get('caseCount')}：{payload}"
    )
    assert payload.get("version") == ctx["version"], f"快照版本不符：{payload}"


@then("基线快照包含该版本下的这两条用例")
def _then_version_baseline_cases(api, ctx):
    rows = _baseline_cases(api, ctx["versionBaseline"]["id"])
    source_ids = {r.get("sourceCaseId") for r in rows}
    expected = set(ctx["versionCaseIds"])
    assert source_ids == expected, f"快照用例与期望不一致：{source_ids} vs {expected}"


@then("按用例 id 创建的快照用例数应为 2")
def _then_selection_baseline_count(ctx):
    payload = ctx["selectionBaseline"]
    assert payload.get("caseCount") == 2, (
        f"按当前筛选结果创建的快照用例数应为 2，实际 {payload.get('caseCount')}：{payload}"
    )


@then("快照中的用例顺序应与给定的 id 顺序一致")
def _then_selection_baseline_order(api, ctx):
    rows = _baseline_cases(api, ctx["selectionBaseline"]["id"])
    actual = [r.get("sourceCaseId") for r in rows]
    assert actual == ctx["selectionCaseIds"], (
        f"快照顺序应与给定 id 顺序一致：期望 {ctx['selectionCaseIds']}，实际 {actual}"
    )


@then("首次导入应返回 imported=2 且 skipped=0")
def _then_first_import_result(ctx):
    resp = ctx["importResp"]
    assert resp.status_code == 200, (
        f"从基线导入应返回 200（需项目管理员权限），实际 {resp.status_code}：{_body_text(resp)}"
    )
    payload = _payload(resp)
    assert payload.get("imported") == 2 and payload.get("skipped") == 0, (
        f"首次导入应全部新建：期望 imported=2/skipped=0，实际 {payload}"
    )


@then("导入的用例应出现在当前项目的用例列表中")
def _then_imported_cases_listed(api, ctx):
    cases = _list_cases(api, ctx, version=ctx["importVersion"])
    by_title = {c.get("title"): c for c in cases}
    for title in ctx["importTitles"]:
        assert title in by_title, (
            f"导入的用例「{title}」未出现在版本 {ctx['importVersion']} 的用例列表中"
        )
        ctx["caseIds"].append(int(by_title[title]["id"]))


@then("再次导入应返回 imported=0 且 skipped=2")
def _then_second_import_result(ctx):
    resp = ctx["reimportResp"]
    assert resp.status_code == 200, (
        f"重复导入应返回 200，实际 {resp.status_code}：{_body_text(resp)}"
    )
    payload = _payload(resp)
    assert payload.get("imported") == 0 and payload.get("skipped") == 2, (
        f"重复导入应按「目录 + 标题」全部跳过：期望 imported=0/skipped=2，实际 {payload}"
    )
