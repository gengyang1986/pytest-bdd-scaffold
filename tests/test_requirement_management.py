"""需求管理 BDD 步骤（pytest-bdd + requests，JSON 接口）。

契约来源（源仓 backend_web @ main）：
  src/main/java/com/lambdatest/app/controller/RequirementController.java
  src/main/java/com/lambdatest/app/service/RequirementService.java
  src/main/java/com/lambdatest/app/service/RequirementEstimateService.java
  src/main/java/com/lambdatest/app/entitytag/EntityTagService.java
  src/main/java/com/lambdatest/app/controller/MetadataController.java
  openapi/backend_web.yaml（tags: requirements）

环境变量（全部由「环境管理」注入，代码里不写默认地址/账号/令牌/字典值）：
  API_BASE_URL（或 UI_BASE_URL）         被测服务地址，ApiClient 会自动补 /api
  API_TOKEN（兼容 SATOKEN / ACCESS_TOKEN）已登录用户的访问令牌
  REQUIREMENT_PROJECT_ID                 可选；缺省取 /test-projects/mine 的第一个项目
  REQUIREMENT_PROVIDER_ID                可选；缺省从 /model-providers 挑已启用且有 Key 的供应商

说明：
  * 需求编号由服务端生成（US-YYYYMMDD-NNNNN），用例只校验格式，不写死值；
  * 删除是软删，接口层只能验证「对外不可见 + 编号不被复用」，内容保留由软删实现保证；
  * AI 估算是外部模型调用，环境没有可用供应商或上游不可用时跳过（不是产品缺陷）。
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import pytest
import requests
from pytest_bdd import given, scenarios, then, when

from api.client import ApiClient
from support.env import get as env_get
from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "requirement_management.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

REQUIREMENT_NO_RE = re.compile(r"^US-\d{8}-\d{5}$")
FIBONACCI_POINTS = {1, 2, 3, 5, 8, 13, 21}
CONFIDENCE_LEVELS = {"low", "medium", "high"}
PROTOBUF_HEADERS = {"Content-Type": "application/x-protobuf", "Accept": "application/x-protobuf"}


# ==================== fixtures ====================


@pytest.fixture(scope="session")
def session_api():
    """被测服务地址 + 访问令牌 + 当前用户，全部来自环境管理。"""
    try:
        base = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    token = _access_token()
    if not token:
        pytest.skip("缺少访问令牌：请在「环境管理」配置 API_TOKEN（或 SATOKEN / ACCESS_TOKEN）")
    client = ApiClient(base)
    headers = {"satoken": token}
    user_id = _current_user_id(client, headers)
    if not user_id:
        pytest.skip("访问令牌不可用：/auth/current 未返回当前用户，请更新环境中的 API_TOKEN")
    return {"base": base, "client": client, "headers": headers, "user_id": user_id, "project_id": None}


@pytest.fixture
def ctx(session_api):
    """场景内共享数据。"""
    return {}


# ==================== 通用辅助 ====================


def _access_token() -> str | None:
    for name in ("API_TOKEN", "SATOKEN", "ACCESS_TOKEN", "QA_API_TOKEN"):
        value = env_get(name)
        if value:
            return value
    return None


def _current_user_id(client: ApiClient, headers: dict) -> int | None:
    resp = client.get("/auth/current", headers=headers)
    if resp.status_code != 200 or not resp.content:
        return None
    try:
        info = pb.parse_user_info(resp.content)
    except Exception:
        return None
    return info.get("id") or None


def _json(resp: requests.Response) -> dict:
    try:
        payload = resp.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {"content": payload}


def _marker(prefix: str = "req") -> str:
    return f"qa-{prefix}-{uuid.uuid4().hex[:10]}"


def _get(ctx: dict, path: str, **params):
    kwargs = {"headers": ctx["headers"]}
    if params:
        kwargs["params"] = params
    return ctx["client"].get(path, **kwargs)


def _post(ctx: dict, path: str, body: dict):
    return ctx["client"].post(path, json=body, headers=ctx["headers"])


def _put(ctx: dict, path: str, body: dict):
    return ctx["client"].put(path, json=body, headers=ctx["headers"])


def _delete(ctx: dict, path: str):
    return ctx["client"].delete(path, headers=ctx["headers"])


def _project_id(session_api: dict) -> int:
    if session_api.get("project_id"):
        return session_api["project_id"]
    override = env_get("REQUIREMENT_PROJECT_ID")
    if override and override.strip().isdigit():
        session_api["project_id"] = int(override.strip())
        return session_api["project_id"]
    resp = session_api["client"].get("/test-projects/mine", headers=session_api["headers"])
    assert resp.status_code == 200, f"读取我可参与的项目失败：{resp.status_code} {resp.text[:300]}"
    projects = resp.json() or []
    if not projects:
        pytest.skip("当前用户在环境中没有任何项目，无法验证需求管理")
    session_api["project_id"] = projects[0]["id"]
    return session_api["project_id"]


def _dict_names(ctx: dict, category: str) -> list[str]:
    resp = _get(ctx, "/metadata", category=category)
    assert resp.status_code == 200, f"读取字典 {category} 失败：{resp.status_code} {resp.text[:300]}"
    names: list[str] = []
    for item in resp.json() or []:
        name = item.get("itemName")
        if name and name not in names:
            names.append(name)
    return names


def _create_requirement(ctx: dict, title: str, **fields):
    body = {"projectId": ctx["project_id"], "title": title}
    body.update({k: v for k, v in fields.items() if v is not None})
    resp = _post(ctx, "/requirements", body)
    return resp.status_code, _json(resp)


def _create_ok(ctx: dict, title: str, **fields) -> dict:
    status, payload = _create_requirement(ctx, title, **fields)
    assert status == 201, f"新建需求失败：status={status} body={payload}"
    return payload


def _new_unique_requirement(ctx: dict, **fields) -> dict:
    marker = _marker()
    created = _create_ok(ctx, f"{marker}-需求", content="<p>自动化创建的需求正文</p>", **fields)
    ctx["marker"] = marker
    ctx["created"] = created
    ctx["requirement_id"] = created.get("id")
    ctx["requirement_no"] = created.get("requirementNo")
    return created


def _list_requirements(ctx: dict, **params) -> dict:
    params.setdefault("projectId", ctx["project_id"])
    params.setdefault("size", 100)
    resp = _get(ctx, "/requirements", **params)
    assert resp.status_code == 200, f"需求列表请求失败：{resp.status_code} {resp.text[:300]}"
    return _json(resp)


def _another_member_id(ctx: dict) -> int | None:
    resp = _get(ctx, f"/test-projects/{ctx['project_id']}/members")
    if resp.status_code != 200:
        return None
    for member in resp.json() or []:
        user_id = member.get("userId")
        if user_id and user_id != ctx["user_id"]:
            return user_id
    return None


def _first_model_id(models: str | None) -> str | None:
    if not models:
        return None
    try:
        parsed = json.loads(models)
    except ValueError:
        return models.strip() or None
    if isinstance(parsed, list) and parsed:
        first = parsed[0]
        if isinstance(first, dict):
            return first.get("modelId") or first.get("id") or first.get("name")
        if isinstance(first, str):
            return first
    return None


def _pick_provider(ctx: dict) -> dict:
    resp = _get(ctx, "/model-providers")
    if resp.status_code != 200:
        pytest.skip(f"无法读取模型供应商列表（{resp.status_code}），跳过 AI 估算验证")
    providers = resp.json() or []
    override = env_get("REQUIREMENT_PROVIDER_ID")
    if override and override.strip().isdigit():
        for provider in providers:
            if provider.get("id") == int(override.strip()):
                return provider
    usable = [p for p in providers if p.get("hasApiKey") and p.get("models")]
    if not usable:
        pytest.skip("环境没有配置 APIKey 与模型的供应商，跳过 AI 估算验证")
    activated = [p for p in usable if p.get("activated")]
    return (activated or usable)[0]


def _register_and_login_non_member(ctx: dict) -> dict:
    """注册一个全新账号并登录，用于验证「非项目成员」视角。"""
    suffix = uuid.uuid4().hex[:12]
    username = f"qa_req_{suffix}"
    password = f"Reqqa{suffix}9!"
    base = ctx["client"].base_url
    reg = requests.post(
        f"{base}/auth/register",
        data=pb.encode_message({1: username, 2: f"{username}@example.com", 3: password}),
        headers=PROTOBUF_HEADERS,
        timeout=30,
    )
    if reg.status_code not in (200, 201):
        pytest.skip(f"环境不允许自助注册（{reg.status_code}），无法准备非成员账号：{reg.text[:200]}")
    login = requests.post(
        f"{base}/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers=PROTOBUF_HEADERS,
        timeout=30,
    )
    assert login.status_code == 200, f"非成员账号登录失败：{login.status_code}"
    parsed = pb.parse_auth_response(login.content)
    token = parsed["tokens"]["access_token"]
    assert token, "登录响应未返回访问令牌"
    return {"username": username, "token": token}


# ==================== Given ====================


@given("需求接口可用且当前项目已就绪")
def _(session_api, ctx):
    ctx["client"] = session_api["client"]
    ctx["headers"] = session_api["headers"]
    ctx["user_id"] = session_api["user_id"]
    ctx["project_id"] = _project_id(session_api)


@given("我已从字典取得可用的需求状态、优先级与需求标签")
def _(ctx):
    statuses = _dict_names(ctx, "requirement_status")
    priorities = _dict_names(ctx, "work_priority")
    tags = _dict_names(ctx, "requirement_tag")
    if not statuses or not priorities or not tags:
        pytest.skip("环境字典缺少 requirement_status / work_priority / requirement_tag，无法验证筛选")
    ctx["dict_statuses"] = statuses
    ctx["dict_priorities"] = priorities
    ctx["dict_tags"] = tags


@given("我已新建一条唯一标题的需求")
def _(ctx):
    _new_unique_requirement(ctx)


@given("我已从字典取得两个可用需求标签与一个非字典标签值")
def _(ctx):
    tags = _dict_names(ctx, "requirement_tag")
    if len(tags) < 2:
        pytest.skip("环境字典 requirement_tag 少于 2 个可用值，无法验证整体覆盖")
    bad = f"qa-nondict-{uuid.uuid4().hex[:8]}"
    while bad in tags:
        bad = f"qa-nondict-{uuid.uuid4().hex[:8]}"
    ctx["tag_a"] = tags[0]
    ctx["tag_b"] = tags[1]
    ctx["tag_bad"] = bad


@given("当前项目存在已启用且配置了模型的供应商")
def _(ctx):
    ctx["provider"] = _pick_provider(ctx)


@given("我已注册并登录一个非项目成员账号")
def _(ctx):
    account = _register_and_login_non_member(ctx)
    ctx["non_member_token"] = account["token"]
    resp = ctx["client"].get("/test-projects/mine", headers={"satoken": account["token"]})
    assert resp.status_code == 200, f"非成员账号读取项目列表失败：{resp.status_code} {resp.text[:200]}"
    project_ids = [p.get("id") for p in (resp.json() or [])]
    if ctx["project_id"] in project_ids:
        pytest.skip("新注册账号意外成为项目成员，无法验证非成员不可见")


# ==================== When ====================


@when("我在当前项目新建一条唯一标题的需求并指定开发与测试责任人")
def _(ctx):
    marker = _marker()
    status, created = _create_requirement(
        ctx,
        f"{marker}-需求",
        content="<p>自动化创建的需求正文</p>",
        devOwnerId=ctx["user_id"],
        testOwnerId=ctx["user_id"],
    )
    ctx["marker"] = marker
    ctx["created"] = created
    ctx["create_status"] = status
    ctx["requirement_id"] = created.get("id")
    ctx["requirement_no"] = created.get("requirementNo")


@when("我创建三条带唯一版本标记的筛选样本需求")
def _(ctx):
    marker = _marker("filter")
    version = f"{marker}-v1"
    other_version = f"{marker}-v2"
    status = ctx["dict_statuses"][0]
    other_status = ctx["dict_statuses"][1] if len(ctx["dict_statuses"]) > 1 else status
    priority = ctx["dict_priorities"][0]
    other_priority = ctx["dict_priorities"][1] if len(ctx["dict_priorities"]) > 1 else priority
    user_id = ctx["user_id"]
    other_uid = _another_member_id(ctx) or user_id

    main = _create_ok(ctx, f"{marker}-主样本", version=version, status=status, priority=priority,
                      devOwnerId=user_id, testOwnerId=user_id)
    dev = _create_ok(ctx, f"{marker}-开发责任人样本", version=version, status=status, priority=priority,
                     devOwnerId=user_id, testOwnerId=other_uid)
    distractor = _create_ok(ctx, f"{marker}-干扰样本", version=other_version, status=other_status,
                            priority=other_priority, devOwnerId=other_uid, testOwnerId=other_uid)

    tag = ctx["dict_tags"][0]
    tag_resp = _put(ctx, f"/requirements/{main['id']}/tags", {"tags": [tag]})
    assert tag_resp.status_code == 200, f"样本打标签失败：{tag_resp.status_code} {tag_resp.text[:200]}"

    ctx.update({
        "filter_marker": marker,
        "filter_version": version,
        "filter_other_version": other_version,
        "filter_status": status,
        "filter_other_status": other_status,
        "filter_priority": priority,
        "filter_other_priority": other_priority,
        "filter_tag": tag,
        "sample_main": main,
        "sample_dev": dev,
        "sample_distractor": distractor,
    })


@when("我编辑该需求的标题与正文")
def _(ctx):
    created = ctx["created"]
    body = {
        "title": f"{ctx['marker']}-已编辑需求",
        "content": "<p>编辑后的需求正文</p>",
    }
    # 其余字段原样回传，避免编辑把状态/责任人等清空
    for key in ("status", "version", "priority", "devOwnerId", "testOwnerId",
                "acceptanceCriteria", "storyPoints", "estimateSource", "estimateNote"):
        if created.get(key) is not None:
            body[key] = created[key]
    resp = _put(ctx, f"/requirements/{ctx['requirement_id']}", body)
    ctx["edit_status"] = resp.status_code
    ctx["edited"] = _json(resp)
    ctx["edited_request"] = body


@when("我删除该需求")
def _(ctx):
    ctx["delete_resp"] = _delete(ctx, f"/requirements/{ctx['requirement_id']}")


@when("我将该需求标签整体覆盖为第一个字典标签")
def _(ctx):
    resp = _put(ctx, f"/requirements/{ctx['requirement_id']}/tags", {"tags": [ctx["tag_a"]]})
    assert resp.status_code == 200, f"覆盖标签失败：{resp.status_code} {resp.text[:200]}"
    ctx["tag_result_a"] = _json(resp)


@when("我将该需求标签整体覆盖为两个字典标签加一个非字典标签")
def _(ctx):
    body = {"tags": [ctx["tag_a"], ctx["tag_b"], ctx["tag_bad"]]}
    resp = _put(ctx, f"/requirements/{ctx['requirement_id']}/tags", body)
    assert resp.status_code == 200, f"覆盖标签失败：{resp.status_code} {resp.text[:200]}"
    ctx["tag_result_b"] = _json(resp)


@when("我请求 AI 估算一条唯一标题需求的故事点")
def _(ctx):
    marker = _marker("estimate")
    title = f"{marker}-估算需求"
    before = _list_requirements(ctx, q=marker)
    assert before.get("total") == 0, f"估算前置数据污染（唯一标题已存在需求）：{before}"
    body = {
        "projectId": ctx["project_id"],
        "title": title,
        "content": "<p>需要为需求提供故事点的 AI 估算建议</p>",
        "acceptanceCriteria": "<ul><li>返回建议值且不落库</li></ul>",
        "providerId": ctx["provider"]["id"],
    }
    model_id = _first_model_id(ctx["provider"].get("models"))
    if model_id:
        body["modelId"] = model_id
    resp = _post(ctx, "/requirements/estimate", body)
    ctx["estimate_marker"] = marker
    ctx["estimate_title"] = title
    ctx["estimate_status"] = resp.status_code
    ctx["estimate_body"] = _json(resp)
    if resp.status_code == 502:
        pytest.skip(f"模型供应商上游不可用，无法验证估算建议：{ctx['estimate_body']}")


@when("我采用估算建议保存需求")
def _(ctx):
    status, created = _create_requirement(
        ctx,
        ctx["estimate_title"],
        content="<p>需要为需求提供故事点的 AI 估算建议</p>",
        storyPoints=ctx["suggested_points"],
        estimateSource="ai",
        estimateNote=(ctx["estimate_body"].get("rationale") or "")[:200] or None,
    )
    ctx["adopt_status"] = status
    ctx["adopted"] = created


@when("我以项目成员身份按需求编号打开需求")
def _(ctx):
    resp = _get(ctx, f"/requirements/by-no/{ctx['requirement_no']}")
    ctx["member_status"] = resp.status_code
    ctx["member_detail"] = _json(resp)


@when("我以非成员身份按需求编号打开该需求")
def _(ctx):
    resp = ctx["client"].get(f"/requirements/by-no/{ctx['requirement_no']}",
                             headers={"satoken": ctx["non_member_token"]})
    ctx["non_member_status"] = resp.status_code
    ctx["non_member_text"] = resp.text or ""


# ==================== Then ====================


@then("新建需求响应状态码为 201")
def _(ctx):
    assert ctx["create_status"] == 201, f"期望 201，实际 {ctx['create_status']}，响应：{ctx['created']}"


@then("新建需求的需求编号应符合 US-YYYYMMDD-NNNNN 格式")
def _(ctx):
    requirement_no = ctx["created"].get("requirementNo") or ""
    assert REQUIREMENT_NO_RE.match(requirement_no), f"需求编号格式不符（应为 US-YYYYMMDD-NNNNN）：{requirement_no!r}"


@then("新建需求的开发责任人与测试责任人为当前用户")
def _(ctx):
    created = ctx["created"]
    assert created.get("devOwnerId") == ctx["user_id"], f"开发责任人不符：{created.get('devOwnerId')}"
    assert created.get("testOwnerId") == ctx["user_id"], f"测试责任人不符：{created.get('testOwnerId')}"


@then("按新建需求的需求编号可以取到同一条需求")
def _(ctx):
    resp = _get(ctx, f"/requirements/by-no/{ctx['requirement_no']}")
    assert resp.status_code == 200, f"按编号取需求失败：{resp.status_code} {resp.text[:200]}"
    detail = _json(resp)
    assert detail.get("id") == ctx["requirement_id"], f"按编号取到的需求不一致：{detail}"
    assert detail.get("requirementNo") == ctx["requirement_no"], f"编号不一致：{detail}"


@then("按版本筛选应只返回该版本的需求")
def _(ctx):
    page = _list_requirements(ctx, version=ctx["filter_version"], q=ctx["filter_marker"])
    content = page.get("content") or []
    ids = [row.get("id") for row in content]
    assert ctx["sample_main"]["id"] in ids, f"版本筛选未命中主样本：{ids}"
    assert ctx["sample_distractor"]["id"] not in ids, f"版本筛选串入了其它版本：{ids}"
    assert all(row.get("version") == ctx["filter_version"] for row in content), f"返回了非目标版本：{content}"


@then("按状态筛选应只返回该状态的需求")
def _(ctx):
    page = _list_requirements(ctx, version=ctx["filter_version"], status=ctx["filter_status"],
                              q=ctx["filter_marker"])
    content = page.get("content") or []
    ids = [row.get("id") for row in content]
    assert ctx["sample_main"]["id"] in ids, f"状态筛选未命中主样本：{ids}"
    assert all(row.get("status") == ctx["filter_status"] for row in content), f"返回了非目标状态：{content}"
    if ctx["filter_other_status"] != ctx["filter_status"]:
        assert ctx["sample_distractor"]["id"] not in ids, "状态筛选串入了其它状态"


@then("按优先级筛选应只返回该优先级的需求")
def _(ctx):
    page = _list_requirements(ctx, version=ctx["filter_version"], priority=ctx["filter_priority"],
                              q=ctx["filter_marker"])
    content = page.get("content") or []
    ids = [row.get("id") for row in content]
    assert ctx["sample_main"]["id"] in ids, f"优先级筛选未命中主样本：{ids}"
    assert all(row.get("priority") == ctx["filter_priority"] for row in content), f"返回了非目标优先级：{content}"
    if ctx["filter_other_priority"] != ctx["filter_priority"]:
        assert ctx["sample_distractor"]["id"] not in ids, "优先级筛选串入了其它优先级"


@then("按责任人筛选应命中开发或测试责任人匹配的需求")
def _(ctx):
    page = _list_requirements(ctx, owner=ctx["user_id"], q=ctx["filter_marker"])
    content = page.get("content") or []
    ids = [row.get("id") for row in content]
    assert ctx["sample_main"]["id"] in ids, f"责任人筛选未命中主样本：{ids}"
    assert ctx["sample_dev"]["id"] in ids, f"责任人筛选未覆盖「测试责任人命中」的样本：{ids}"
    assert all(ctx["user_id"] in (row.get("devOwnerId"), row.get("testOwnerId")) for row in content), \
        f"责任人筛选返回了开发与测试责任人均不匹配的需求：{content}"


@then("按测试责任人筛选应只返回测试责任人匹配的需求")
def _(ctx):
    page = _list_requirements(ctx, testOwner=ctx["user_id"], q=ctx["filter_marker"])
    content = page.get("content") or []
    ids = [row.get("id") for row in content]
    assert ctx["sample_main"]["id"] in ids, f"测试责任人筛选未命中主样本：{ids}"
    assert all(row.get("testOwnerId") == ctx["user_id"] for row in content), \
        f"测试责任人筛选返回了测试责任人不匹配的需求：{content}"


@then("按关键词筛选应能按标题或需求编号命中")
def _(ctx):
    marker = ctx["filter_marker"]
    page = _list_requirements(ctx, q=marker)
    content = page.get("content") or []
    ids = [row.get("id") for row in content]
    assert ctx["sample_main"]["id"] in ids, f"关键词未命中标题：{ids}"
    assert ctx["sample_distractor"]["id"] in ids, f"关键词未命中同标记的另一条需求：{ids}"
    assert all(marker in (row.get("title") or "") or marker in (row.get("requirementNo") or "")
               for row in content), f"关键词筛选返回了不含关键词的需求：{content}"
    by_no = _list_requirements(ctx, q=ctx["sample_main"]["requirementNo"])
    assert ctx["sample_main"]["id"] in [row.get("id") for row in (by_no.get("content") or [])], \
        "关键词未能按需求编号命中"


@then("按标签筛选应只返回已标记该标签的需求")
def _(ctx):
    page = _list_requirements(ctx, tags=ctx["filter_tag"], q=ctx["filter_marker"])
    content = page.get("content") or []
    ids = [row.get("id") for row in content]
    assert ids == [ctx["sample_main"]["id"]], f"标签筛选结果异常（应只有打过该标签的主样本）：{ids}"
    assert all(ctx["filter_tag"] in (row.get("tags") or []) for row in content), \
        f"标签筛选返回了未标记该标签的需求：{content}"


@then("编辑需求响应状态码为 200")
def _(ctx):
    assert ctx["edit_status"] == 200, f"编辑需求失败：{ctx['edit_status']} {ctx['edited']}"


@then("编辑后的需求编号与编辑前一致")
def _(ctx):
    assert ctx["edited"].get("requirementNo") == ctx["requirement_no"], \
        f"编辑后编号被改变：{ctx['edited'].get('requirementNo')} != {ctx['requirement_no']}"


@then("编辑后的标题与正文已更新")
def _(ctx):
    request = ctx["edited_request"]
    assert ctx["edited"].get("title") == request["title"], f"响应标题未更新：{ctx['edited']}"
    assert ctx["edited"].get("content") == request["content"], f"响应正文未更新：{ctx['edited']}"
    detail_resp = _get(ctx, f"/requirements/{ctx['requirement_id']}")
    assert detail_resp.status_code == 200, f"编辑后按 id 取需求失败：{detail_resp.status_code}"
    detail = _json(detail_resp)
    assert detail.get("title") == request["title"], f"详情标题未更新：{detail}"
    assert detail.get("content") == request["content"], f"详情正文未更新：{detail}"
    assert detail.get("requirementNo") == ctx["requirement_no"], f"详情编号被改变：{detail}"


@then("删除需求响应状态码为 200 且响应体为空")
def _(ctx):
    resp = ctx["delete_resp"]
    assert resp.status_code == 200, f"删除需求失败：{resp.status_code} {resp.text[:200]}"
    assert resp.content.strip() in (b"", b"null"), f"删除成功响应应为空响应体，实际：{resp.content!r}"


@then("需求列表不再展示该需求")
def _(ctx):
    page = _list_requirements(ctx, q=ctx["marker"])
    ids = [row.get("id") for row in (page.get("content") or [])]
    assert ctx["requirement_id"] not in ids, f"已删除需求仍出现在列表中：{ids}"
    assert page.get("total") == 0, f"已删除需求仍被计入 total：{page}"


@then("按需求编号与需求 id 均查不到该需求")
def _(ctx):
    by_no = _get(ctx, f"/requirements/by-no/{ctx['requirement_no']}")
    assert by_no.status_code == 404, f"已删除需求按编号仍可访问：{by_no.status_code} {by_no.text[:200]}"
    by_id = _get(ctx, f"/requirements/{ctx['requirement_id']}")
    assert by_id.status_code == 404, f"已删除需求按 id 仍可访问：{by_id.status_code} {by_id.text[:200]}"


@then("之后新建的需求不会复用被删除需求的编号")
def _(ctx):
    status, created = _create_requirement(ctx, f"{ctx['marker']}-新需求")
    assert status == 201, f"删除后继续新建需求失败：{status} {created}"
    new_no = created.get("requirementNo") or ""
    assert new_no != ctx["requirement_no"], f"需求编号被回收复用：{new_no}"
    assert REQUIREMENT_NO_RE.match(new_no), f"新需求编号格式不符：{new_no!r}（编号与内容应保留在库中，不重排）"


@then("该需求的标签列表只包含第一个字典标签")
def _(ctx):
    resp = _get(ctx, f"/requirements/{ctx['requirement_id']}/tags")
    assert resp.status_code == 200, f"读取需求标签失败：{resp.status_code}"
    names = resp.json() or []
    assert names == [ctx["tag_a"]], f"期望只包含字典标签 {ctx['tag_a']}，实际 {names}"


@then("该需求的标签只保留两个字典标签且非字典标签被忽略")
def _(ctx):
    resp = _get(ctx, f"/requirements/{ctx['requirement_id']}/tags")
    assert resp.status_code == 200, f"读取需求标签失败：{resp.status_code}"
    names = resp.json() or []
    assert sorted(names) == sorted([ctx["tag_a"], ctx["tag_b"]]), f"整体覆盖结果不符：{names}"
    assert ctx["tag_bad"] not in names, f"非字典标签被写入：{names}"
    returned = ctx["tag_result_b"].get("tags") or []
    assert ctx["tag_bad"] not in returned, f"覆盖接口返回了非字典标签：{returned}"
    assert sorted(returned) == sorted([ctx["tag_a"], ctx["tag_b"]]), f"覆盖接口返回值不符：{returned}"


@then("估算响应应为建议值且故事点属于斐波那契集合")
def _(ctx):
    assert ctx["estimate_status"] == 200, \
        f"估算失败：{ctx['estimate_status']} {ctx['estimate_body']}"
    body = ctx["estimate_body"]
    points = body.get("points")
    assert points in FIBONACCI_POINTS, f"故事点未归一化为 1/2/3/5/8/13/21：{points!r}"
    assert body.get("confidence") in CONFIDENCE_LEVELS, f"confidence 取值异常：{body.get('confidence')!r}"
    assert isinstance(body.get("sampleSize"), int), f"sampleSize 应为整数：{body.get('sampleSize')!r}"
    assert isinstance(body.get("rationale"), str), f"rationale 应为文本：{body.get('rationale')!r}"
    ctx["suggested_points"] = points


@then("估算接口不应创建任何需求记录")
def _(ctx):
    page = _list_requirements(ctx, q=ctx["estimate_marker"])
    assert page.get("total") == 0, f"估算接口把建议直接落库了：{page}"


@then("保存后的故事点与建议一致且估算来源为 ai")
def _(ctx):
    assert ctx["adopt_status"] == 201, f"采用建议保存需求失败：{ctx['adopt_status']} {ctx['adopted']}"
    adopted = ctx["adopted"]
    assert adopted.get("storyPoints") == ctx["suggested_points"], \
        f"保存的故事点与建议不一致：{adopted.get('storyPoints')} != {ctx['suggested_points']}"
    assert adopted.get("estimateSource") == "ai", f"估算来源应为 ai：{adopted.get('estimateSource')!r}"


@then("成员按编号打开需求应返回同一条需求详情")
def _(ctx):
    assert ctx["member_status"] == 200, f"成员按编号打开需求失败：{ctx['member_status']} {ctx['member_detail']}"
    detail = ctx["member_detail"]
    assert detail.get("id") == ctx["requirement_id"], f"深链打开的需求不一致：{detail}"
    assert detail.get("requirementNo") == ctx["requirement_no"], f"深链编号不一致：{detail}"
    assert detail.get("title") == ctx["created"].get("title"), f"深链标题不一致：{detail}"


@then("非成员按编号访问应返回 404 且不泄露需求是否存在")
def _(ctx):
    assert ctx["non_member_status"] == 404, \
        f"非成员访问应返回 404（与不存在同形），实际 {ctx['non_member_status']}：{ctx['non_member_text'][:200]}"
    text = ctx["non_member_text"]
    assert ctx["requirement_no"] not in text, f"404 响应泄露了需求编号：{text[:200]}"
    assert (ctx["created"].get("title") or "") not in text, f"404 响应泄露了需求标题：{text[:200]}"