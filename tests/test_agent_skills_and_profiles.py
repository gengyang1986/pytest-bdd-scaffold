"""智能体技能（/api/agent-skills）与 Agent 配置档案（/api/agent-profiles）BDD 步骤。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/AgentSkillController.java
      GET    /api/agent-skills                      200 {"skills":[...]}
      GET    /api/agent-skills/instructions-budget  200 {budget, bodyBudget, nameDescMaxChars, instructionsMaxChars}
      POST   /api/agent-skills                      201 技能视图；同归属同名 -> 422「同一归属下已存在同名技能：<name>」
      POST   /api/agent-skills/import               201（multipart 字段 file，query scope/projectId/userId）
      PUT    /api/agent-skills/{id}                 200；已删除/不可见 -> 404
      GET    /api/agent-skills/{id}/files           200 {"files":[{path,contentType,sizeBytes}]}
      GET    /api/agent-skills/{id}/files/content   200 {path,contentType,sizeBytes,content}；非文本 -> 415
      GET    /api/agent-skills/{id}/files/download  200 附件下载（Content-Disposition: attachment）；不存在 -> 404
      DELETE /api/agent-skills/{id}                 204（软删除）
  src/main/java/com/lambdatest/app/controller/AgentProfileController.java
      GET    /api/agent-profiles                    200 {"agents":[...]}（含 skillIds 挂载列表）
      POST   /api/agent-profiles                    201
      PUT    /api/agent-profiles/{id}               200（skillIds=[] 表示清空挂载）
      DELETE /api/agent-profiles/{id}               204
  鉴权：ApiLoginFilter 要求除 /api/auth/{login,register,refresh,logout} 外的 /api/** 携带 satoken；
       用户级（scope=user）资源只需本人身份，故本用例自注册随机账号 -> 登录拿 token 与 userId，
       不依赖环境既有数据，baseUrl / 账号 / token 均来自环境配置。
"""

from __future__ import annotations

import io
import uuid
import zipfile

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env
from utils import protobuf_min as pb

scenarios("../features/agent-skills-and-profiles.feature")

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"

SKILL_ZIP_FILENAME = "qa-skill-pack.zip"
GUIDE_PATH = "references/guide.md"
CHECKLIST_PATH = "references/checklist.txt"
GUIDE_TEXT = "# 技能参考指南\n\n只读取与当前测试仓 framework 对应的参考。\n"
CHECKLIST_TEXT = "- 校验接口返回 200\n- 校验错误提示可读\n"
SKILL_MD_BODY = "先读技能目录，再按需读取参考文件。"
ZIP_DESCRIPTION = "BDD 导入技能包校验"


# ==================== 环境 / 登录 ====================

def _api_base_url() -> str:
    """接口根地址只从环境读取：API_BASE_URL 优先，其次 UI_BASE_URL/BASE_URL + /api。"""
    value = env.get("API_BASE_URL")
    if value:
        value = value.rstrip("/")
        return value if value.endswith("/api") else f"{value}/api"
    ui = env.get("UI_BASE_URL") or env.get("BASE_URL")
    if ui:
        return f"{ui.rstrip('/')}/api"
    pytest.skip("未配置 API_BASE_URL（或 UI_BASE_URL/BASE_URL）：请在环境管理中配置接口根地址")


def _login(client: ApiClient):
    """优先用环境变量里的固定账号登录；未配置时自注册随机账号，保证用例可重复执行。"""
    username = env.get("BDD_USERNAME") or env.get("API_USERNAME")
    password = env.get("BDD_PASSWORD") or env.get("API_PASSWORD")
    if not (username and password):
        username = f"qa_skill_{uuid.uuid4().hex[:12]}"
        password = f"Skillqa{uuid.uuid4().hex[:8]}9"
        resp = client.post(
            "/auth/register",
            data=pb.encode_message({1: username, 2: f"{username}@example.com", 3: password}),
            headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
        )
        assert resp.status_code in (200, 201), (
            f"前置注册随机账号失败：status={resp.status_code} body={resp.text[:500]!r}"
        )
    resp = client.post(
        "/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
    )
    assert resp.status_code == 200, (
        f"登录失败：status={resp.status_code}；请检查环境管理中的接口账号配置"
    )
    parsed = pb.parse_auth_response(resp.content)
    token = parsed["tokens"]["access_token"]
    assert token, "登录响应缺少 access token"
    return token, parsed["user"]


@pytest.fixture(scope="session")
def session_ctx():
    client = ApiClient(base_url=_api_base_url())
    token, user = _login(client)
    client.session.headers.update({"satoken": token, "Accept": "application/json"})
    return {"client": client, "token": token, "user": user}


@pytest.fixture
def ctx():
    """场景内共享数据（每次场景一份）。"""
    return {}


# ==================== 辅助函数 ====================

def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _record(ctx, resp):
    ctx["last"] = resp
    try:
        ctx["json"] = resp.json()
    except ValueError:
        ctx["json"] = None
    return resp


def _new_skill_body(ctx):
    return {
        "name": _unique("qa-skill"),
        "scope": "user",
        "userId": ctx["user"]["id"],
        "description": "BDD 技能创建校验",
        "instructions": "创建时的指令正文",
        "tools": ["builtin:search_repo_code"],
    }


def _build_skill_zip(name: str, description: str) -> bytes:
    """构造 Claude/Agent Skills 风格技能包：SKILL.md(frontmatter) + references/**。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "SKILL.md",
            "---\n"
            f"name: {name}\n"
            f"description: {description}\n"
            "tools: builtin:search_repo_code\n"
            "---\n\n"
            f"{SKILL_MD_BODY}\n",
        )
        zf.writestr(GUIDE_PATH, GUIDE_TEXT)
        zf.writestr(CHECKLIST_PATH, CHECKLIST_TEXT)
    return buffer.getvalue()


def _import_skill_zip(ctx):
    client, user = ctx["client"], ctx["user"]
    name = _unique("qa-zip")
    files = {"file": (SKILL_ZIP_FILENAME, _build_skill_zip(name, ZIP_DESCRIPTION), "application/zip")}
    resp = client.post(
        "/agent-skills/import",
        params={"scope": "user", "userId": user["id"]},
        files=files,
    )
    _record(ctx, resp)
    if resp.status_code == 201 and isinstance(ctx["json"], dict):
        ctx["imported"] = {
            "id": ctx["json"].get("id"),
            "name": name,
            "description": ZIP_DESCRIPTION,
        }
    return resp


def _list_user_skills(client):
    return client.get("/agent-skills", params={"scope": "user"})


# ==================== 背景 ====================

@given("我以已登录的测试账号身份调用技能与配置档案接口")
def _(session_ctx, ctx):
    ctx["client"] = session_ctx["client"]
    ctx["user"] = session_ctx["user"]
    assert session_ctx["token"], "缺少登录 token"
    assert ctx["user"]["id"] > 0, f"登录响应未返回有效用户 id：{ctx['user']}"


# ==================== 场景 1：列表与指令长度预算 ====================

@when(parsers.parse('我按级别 "{scope}" 查询技能列表'))
def _(ctx, scope):
    ctx["query_scope"] = scope
    _record(ctx, ctx["client"].get("/agent-skills", params={"scope": scope}))


@then("技能列表中的每项都包含名称、级别与指令字段")
def _(ctx):
    payload = ctx["json"] or {}
    skills = payload.get("skills")
    assert isinstance(skills, list), f"skills 应为数组：{payload}"
    for item in skills:
        for key in ("id", "name", "scope", "description", "instructions", "tools", "enabled"):
            assert key in item, f"技能项缺少字段 {key}：{item}"
        assert item["scope"] == ctx["query_scope"], (
            f"级别过滤未生效：期望 {ctx['query_scope']}，实际 {item['scope']}"
        )


@when("我查询技能指令长度预算")
def _(ctx):
    _record(ctx, ctx["client"].get("/agent-skills/instructions-budget"))


@then("预算中的正文预算等于总预算减去目录预算")
def _(ctx):
    payload = ctx["json"] or {}
    budget = payload.get("budget")
    body_budget = payload.get("bodyBudget")
    assert isinstance(budget, int) and budget > 0, f"budget 非法：{payload}"
    # 源码：目录预算 = max(200, budget/3)，正文预算 = max(0, budget - 目录预算)
    catalog_budget = max(200, budget // 3)
    assert body_budget == max(0, budget - catalog_budget), (
        f"bodyBudget 与总预算不自洽：budget={budget} bodyBudget={body_budget}"
    )
    assert payload.get("nameDescMaxChars", 0) > 0, f"nameDescMaxChars 非法：{payload}"
    assert payload.get("instructionsMaxChars", 0) > 0, f"instructionsMaxChars 非法：{payload}"


# ==================== 场景 2：新建 / 编辑 / 删除 ====================

@when("我创建一个用户级技能")
def _(ctx):
    body = _new_skill_body(ctx)
    ctx["skill_body"] = body
    _record(ctx, ctx["client"].post("/agent-skills", json=body))
    if ctx["last"].status_code == 201 and isinstance(ctx["json"], dict):
        ctx["skill"] = ctx["json"]


@then("返回的技能包含创建时提交的名称、级别与指令")
def _(ctx):
    body = ctx["skill_body"]
    view = ctx.get("skill")
    assert view, "创建响应缺少技能内容"
    assert view["name"] == body["name"], f"名称不一致：{view}"
    assert view["scope"] == "user", f"级别不一致：{view}"
    assert view["userId"] == ctx["user"]["id"], f"归属用户不一致：{view}"
    assert view["instructions"] == body["instructions"], f"指令正文不一致：{view}"
    assert view["description"] == body["description"], f"描述不一致：{view}"
    assert view["enabled"] is True, f"新建技能应为启用状态：{view}"
    assert body["tools"][0] in view["tools"], f"工具标识未保存：{view}"
    assert view["referencesMode"] in ("inline", "on_demand"), f"referencesMode 非法：{view}"


@when("我用相同名称在同一归属下再次创建技能")
def _(ctx):
    _record(ctx, ctx["client"].post("/agent-skills", json=dict(ctx["skill_body"])))


@then(parsers.parse('错误提示包含 "{text}"'))
def _(ctx, text):
    payload = ctx["json"] or {}
    message = str(payload.get("error", ""))
    assert text in message, f"期望错误提示包含 {text!r}，实际 {message!r}"


@when("我更新该技能的描述与指令正文")
def _(ctx):
    skill = ctx["skill"]
    ctx["skill_update"] = {
        "description": "BDD 更新后的描述",
        "instructions": "更新后的指令正文：先读目录再作答。",
    }
    body = {
        "name": skill["name"],
        "scope": "user",
        "userId": ctx["user"]["id"],
        "tools": skill["tools"],
        **ctx["skill_update"],
    }
    _record(ctx, ctx["client"].put(f"/agent-skills/{skill['id']}", json=body))
    if ctx["last"].status_code == 200 and isinstance(ctx["json"], dict):
        ctx["skill"] = ctx["json"]


@then("返回的技能描述与指令正文已更新")
def _(ctx):
    skill = ctx["skill"]
    assert skill["description"] == ctx["skill_update"]["description"], f"描述未更新：{skill}"
    assert skill["instructions"] == ctx["skill_update"]["instructions"], f"指令正文未更新：{skill}"


@when("我删除该技能")
def _(ctx):
    _record(ctx, ctx["client"].delete(f"/agent-skills/{ctx['skill']['id']}"))


@then("该技能不再出现在我的用户级技能列表中")
def _(ctx):
    resp = _list_user_skills(ctx["client"])
    assert resp.status_code == 200, f"技能列表请求失败：{resp.status_code} {resp.text[:500]}"
    skills = resp.json().get("skills") or []
    ids = [item.get("id") for item in skills]
    names = [item.get("name") for item in skills]
    assert ctx["skill"]["id"] not in ids, f"已删除技能仍出现在列表中：{ctx['skill']['name']}"
    assert ctx["skill"]["name"] not in names, f"已删除技能名称仍出现在列表中：{ctx['skill']['name']}"


@when("我再次更新该技能")
def _(ctx):
    skill = ctx["skill"]
    body = {
        "name": skill["name"],
        "scope": "user",
        "userId": ctx["user"]["id"],
        "instructions": "技能已删除后再次更新的指令正文",
    }
    _record(ctx, ctx["client"].put(f"/agent-skills/{skill['id']}", json=body))


# ==================== 场景 3：导入 zip 并查看文件 ====================

@when("我导入一个包含 SKILL.md 与 references 的技能包")
def _(ctx):
    _import_skill_zip(ctx)


@then("导入的技能名称与描述来自 SKILL.md 的 frontmatter")
def _(ctx):
    imported = ctx.get("imported")
    view = ctx["json"] or {}
    assert imported, f"导入未返回可用的技能标识：{ctx['last'].status_code} {ctx['last'].text[:800]}"
    assert imported["id"], f"导入响应缺少技能 id：{view}"
    assert view.get("name") == imported["name"], f"名称未取自 frontmatter：{view}"
    assert view.get("description") == imported["description"], f"描述未取自 frontmatter：{view}"
    assert view.get("scope") == "user", f"级别与导入参数不一致：{view}"
    assert SKILL_MD_BODY in (view.get("instructions") or ""), f"正文未取自 SKILL.md：{view}"
    assert "builtin:search_repo_code" in view.get("tools", []), f"frontmatter tools 未解析：{view}"


@when("我查看该技能的文件列表")
def _(ctx):
    _record(ctx, ctx["client"].get(f"/agent-skills/{ctx['imported']['id']}/files"))


@then("文件列表包含 references 下的两个文件")
def _(ctx):
    payload = ctx["json"] or {}
    files = payload.get("files")
    assert isinstance(files, list), f"files 应为数组：{payload}"
    paths = {item.get("path") for item in files}
    assert {GUIDE_PATH, CHECKLIST_PATH} <= paths, f"references 文件缺失：{paths}"
    for item in files:
        for key in ("path", "contentType", "sizeBytes"):
            assert key in item, f"文件项缺少字段 {key}：{item}"
        assert item["sizeBytes"] and item["sizeBytes"] > 0, f"文件大小异常：{item}"


@when(parsers.parse('我读取该技能的文件内容 "{path}"'))
def _(ctx, path):
    ctx["read_path"] = path
    _record(ctx, ctx["client"].get(
        f"/agent-skills/{ctx['imported']['id']}/files/content", params={"path": path}
    ))


@then("返回的文件内容与包内文本一致")
def _(ctx):
    payload = ctx["json"] or {}
    assert payload.get("path") == ctx["read_path"], f"返回路径不一致：{payload}"
    assert payload.get("content") == GUIDE_TEXT, f"返回内容与包内文本不一致：{payload.get('content')!r}"
    assert payload.get("sizeBytes") == len(GUIDE_TEXT.encode("utf-8")), f"sizeBytes 不一致：{payload}"


@then(parsers.parse('返回的文件内容类型为 "{expected}"'))
def _(ctx, expected):
    actual = (ctx["json"] or {}).get("contentType")
    assert actual == expected, f"内容类型期望 {expected!r}，实际 {actual!r}"


# ==================== 场景 4：下载技能文件 ====================

@given("我导入了一个带 references 的技能包")
def _(ctx):
    resp = _import_skill_zip(ctx)
    assert resp.status_code == 201, f"前置导入技能包失败：status={resp.status_code} body={resp.text[:800]!r}"
    assert ctx["imported"]["id"], "前置导入未返回技能 id"


@when(parsers.parse('我下载该技能的文件 "{path}"'))
def _(ctx, path):
    _record(ctx, ctx["client"].get(
        f"/agent-skills/{ctx['imported']['id']}/files/download", params={"path": path}
    ))


@then(parsers.parse('响应头以附件形式声明文件名为 "{filename}"'))
def _(ctx, filename):
    headers = ctx["last"].headers
    disposition = headers.get("Content-Disposition") or headers.get("content-disposition") or ""
    assert "attachment" in disposition.lower(), f"未声明为附件下载：{disposition!r}"
    assert filename in disposition, f"下载文件名不是 {filename}：{disposition!r}"


@then("下载到的字节与包内文本一致")
def _(ctx):
    body = ctx["last"].content
    assert body == GUIDE_TEXT.encode("utf-8"), f"下载内容与包内文本不一致：{body[:200]!r}"


@when(parsers.parse('我下载该技能中不存在的文件 "{path}"'))
def _(ctx, path):
    _record(ctx, ctx["client"].get(
        f"/agent-skills/{ctx['imported']['id']}/files/download", params={"path": path}
    ))


# ==================== 场景 5：Agent 配置档案 ====================

@given("我已创建了一个用户级技能")
def _(ctx):
    body = _new_skill_body(ctx)
    resp = ctx["client"].post("/agent-skills", json=body)
    assert resp.status_code == 201, f"前置创建技能失败：status={resp.status_code} body={resp.text[:800]!r}"
    ctx["skill_body"] = body
    ctx["skill"] = resp.json()
    assert ctx["skill"].get("id"), f"前置技能创建未返回 id：{ctx['skill']}"


@when("我创建一个挂载该技能的 Agent 配置档案")
def _(ctx):
    body = {
        "name": _unique("qa-agent"),
        "scope": "user",
        "userId": ctx["user"]["id"],
        "description": "BDD 配置档案校验",
        "systemPrompt": "你是测试助手，只回答测试相关问题。",
        "skillIds": [ctx["skill"]["id"]],
    }
    ctx["agent_body"] = body
    _record(ctx, ctx["client"].post("/agent-profiles", json=body))
    if ctx["last"].status_code == 201 and isinstance(ctx["json"], dict):
        ctx["agent"] = ctx["json"]


@then("返回的配置档案挂载了该技能")
def _(ctx):
    body = ctx["agent_body"]
    agent = ctx.get("agent")
    assert agent, "创建响应缺少配置档案内容"
    assert agent["name"] == body["name"], f"名称不一致：{agent}"
    assert agent["scope"] == "user" and agent["userId"] == ctx["user"]["id"], f"归属不一致：{agent}"
    assert agent["systemPrompt"] == body["systemPrompt"], f"系统提示词不一致：{agent}"
    assert agent["enabled"] is True, f"新建配置档案应为启用状态：{agent}"
    assert ctx["skill"]["id"] in agent["skillIds"], f"技能挂载未生效：{agent}"


@when("我更新该配置档案的描述与系统提示词并清空技能挂载")
def _(ctx):
    agent = ctx["agent"]
    ctx["agent_update"] = {
        "description": "更新后的档案描述",
        "systemPrompt": "更新后的系统提示词：先确认测试仓的 framework 再给结论。",
    }
    body = {
        "name": agent["name"],
        "scope": "user",
        "userId": ctx["user"]["id"],
        "skillIds": [],
        **ctx["agent_update"],
    }
    _record(ctx, ctx["client"].put(f"/agent-profiles/{agent['id']}", json=body))
    if ctx["last"].status_code == 200 and isinstance(ctx["json"], dict):
        ctx["agent"] = ctx["json"]


@then("返回的配置档案技能挂载为空")
def _(ctx):
    agent = ctx["agent"]
    assert agent["skillIds"] == [], f"技能挂载未清空：{agent}"
    assert agent["description"] == ctx["agent_update"]["description"], f"描述未更新：{agent}"
    assert agent["systemPrompt"] == ctx["agent_update"]["systemPrompt"], f"系统提示词未更新：{agent}"


@when("我删除该配置档案")
def _(ctx):
    _record(ctx, ctx["client"].delete(f"/agent-profiles/{ctx['agent']['id']}"))


@then("该配置档案不再出现在我的用户级配置列表")
def _(ctx):
    resp = ctx["client"].get("/agent-profiles", params={"scope": "user"})
    assert resp.status_code == 200, f"配置档案列表请求失败：{resp.status_code} {resp.text[:500]}"
    agents = resp.json().get("agents") or []
    ids = [item.get("id") for item in agents]
    names = [item.get("name") for item in agents]
    assert ctx["agent"]["id"] not in ids, f"已删除配置档案仍出现在列表中：{ctx['agent']['name']}"
    assert ctx["agent"]["name"] not in names, f"已删除配置档案名称仍出现在列表中：{ctx['agent']['name']}"


# ==================== 通用断言 ====================

@then(parsers.parse("响应状态码为 {expected:d}"))
def _(ctx, expected):
    resp = ctx.get("last")
    assert resp is not None, "尚未发起任何请求"
    assert resp.status_code == expected, (
        f"期望状态码 {expected}，实际 {resp.status_code}；响应体：{resp.text[:1000]!r}"
    )