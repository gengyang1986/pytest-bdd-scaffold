"""数据工厂（data-factory）BDD 步骤：pytest-bdd + requests 的接口级验证。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/DataFactoryController.java
  src/main/java/com/lambdatest/app/datafactory/DataFactoryService.java
  src/main/java/com/lambdatest/app/apitest/ApiTestEnvService.java（环境 ↔ 数据工厂关联）

约定：
  * 地址只来自 API_BASE_URL / UI_BASE_URL（utils.env.api_base_url），不硬编码 baseUrl；
  * 账号只来自环境变量 API_USERNAME / API_PASSWORD，项目只来自 PROJECT_ID；
    未配置时自注册随机账号并新建项目（创建者自动获得项目级 admin），
    因此不硬编码账号、Token、项目或数据工厂列值；
  * 敏感列取值随机生成，断言只比对掩码 / 结构，可重复执行。
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import requests
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env as envcfg
from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "data-factory.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
SEQ_COLUMN = "case_no"
SEQ_PREFIX = "QA-"          # 与 feature 中的 "QA-0001" 用例数据一致
SECRET_COLUMN = "api_token"
MASK = "***"


# --------------------------------------------------------------------------- 工具

def _unique(prefix: str) -> str:
    """随机后缀：避免与既有数据重名，保证用例可重复执行。"""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _sequence_column(name: str, start: int, end: int, pad: int, prefix: str) -> dict:
    return {"name": name, "type": "sequence", "start": start, "end": end,
            "pad": pad, "prefix": prefix}


def _body_text(resp: requests.Response, limit: int = 400) -> str:
    try:
        return resp.text[:limit]
    except Exception:  # pragma: no cover - 二进制响应
        return f"<{len(resp.content)} bytes>"


def _payload(resp: requests.Response) -> dict:
    if not resp.content:
        return {}
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _quiet(func, *args, **kwargs) -> None:
    """清理阶段失败不影响用例结论。"""
    try:
        func(*args, **kwargs)
    except Exception:  # pragma: no cover - 仅清理
        pass


# --------------------------------------------------------------------------- 接口封装

class DataFactoryApi:
    """数据工厂相关接口的最小封装；认证走 Sa-Token 的 satoken 请求头。"""

    def __init__(self, base_url: str):
        self.client = ApiClient(base_url)
        self.token: str | None = None

    # ---------- 认证（认证接口是 protobuf 契约） ----------
    def register(self, username: str, email: str, password: str) -> requests.Response:
        return self.client.post(
            "/auth/register",
            data=pb.encode_message({1: username, 2: email, 3: password}),
            headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
        )

    def login(self, username: str, password: str) -> requests.Response:
        resp = self.client.post(
            "/auth/login",
            data=pb.encode_message({1: username, 2: password}),
            headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
        )
        if resp.status_code == 200 and resp.content:
            self.token = pb.parse_auth_response(resp.content)["tokens"]["access_token"]
            self.client.session.headers["satoken"] = self.token
        return resp

    def _headers(self) -> dict:
        return {"satoken": self.token} if self.token else {}

    # ---------- 项目 ----------
    def create_project(self, name: str, code: str) -> requests.Response:
        return self.client.post("/test-projects", json={"name": name, "code": code, "status": "active"},
                                headers=self._headers())

    def delete_project(self, project_id) -> requests.Response:
        return self.client.delete(f"/test-projects/{project_id}", headers=self._headers())

    # ---------- 数据工厂 ----------
    def create_factory(self, project_id, body: dict) -> requests.Response:
        return self.client.post(f"/projects/{project_id}/data-factories", json=body, headers=self._headers())

    def get_factory(self, project_id, factory_id) -> requests.Response:
        return self.client.get(f"/projects/{project_id}/data-factories/{factory_id}",
                               headers=self._headers())

    def update_factory(self, project_id, factory_id, body: dict) -> requests.Response:
        return self.client.put(f"/projects/{project_id}/data-factories/{factory_id}", json=body,
                               headers=self._headers())

    def delete_factory(self, project_id, factory_id) -> requests.Response:
        return self.client.delete(f"/projects/{project_id}/data-factories/{factory_id}",
                                  headers=self._headers())

    def preview_rows(self, project_id, factory_id, page: int = 0, size: int = 50) -> requests.Response:
        return self.client.get(f"/projects/{project_id}/data-factories/{factory_id}/rows",
                               params={"page": page, "size": size}, headers=self._headers())

    # ---------- 接口测试环境（用于制造「被引用」状态） ----------
    def create_env(self, project_id, body: dict) -> requests.Response:
        return self.client.post(f"/projects/{project_id}/api-environments", json=body,
                                headers=self._headers())

    def update_env(self, project_id, env_id, body: dict) -> requests.Response:
        return self.client.put(f"/projects/{project_id}/api-environments/{env_id}", json=body,
                               headers=self._headers())

    def delete_env(self, project_id, env_id) -> requests.Response:
        return self.client.delete(f"/projects/{project_id}/api-environments/{env_id}",
                                  headers=self._headers())


# --------------------------------------------------------------------------- fixtures

@pytest.fixture(scope="session")
def tenant():
    """登录态与项目：优先用环境变量里的账号/项目，缺失时自造随机账号与项目。"""
    try:
        base_url = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))

    api = DataFactoryApi(base_url)
    username = envcfg.get("API_USERNAME")
    password = envcfg.get("API_PASSWORD")
    project_id = envcfg.get("PROJECT_ID") or envcfg.get("TEST_PROJECT_ID")

    if username and password:
        resp = api.login(username, password)
        assert resp.status_code == 200 and api.token, (
            f"使用环境变量账号登录失败：status={resp.status_code}，"
            f"请检查 API_USERNAME / API_PASSWORD 是否属于被测环境"
        )
    else:
        suffix = uuid.uuid4().hex[:12]
        account = {
            "username": f"qa_bdd_df_{suffix}",
            "email": f"qa_bdd_df_{suffix}@example.com",
            "password": f"Dfqa{suffix}9!",
        }
        reg = api.register(**account)
        assert reg.status_code in (200, 201), (
            f"自注册测试账号失败：status={reg.status_code} body={_body_text(reg)}"
        )
        resp = api.login(account["username"], account["password"])
        assert resp.status_code == 200 and api.token, (
            f"自注册账号登录失败：status={resp.status_code} body={_body_text(resp)}"
        )

    created_project = False
    if not project_id:
        code = _unique("bdd-df")
        created = api.create_project(f"BDD 数据工厂 {code}", code)
        assert created.status_code in (200, 201), (
            f"创建测试项目失败：status={created.status_code} body={_body_text(created)}"
        )
        project_id = _payload(created)["id"]
        created_project = True

    try:
        project_id = int(project_id)
    except (TypeError, ValueError):
        pass

    yield {"api": api, "project_id": project_id}

    if created_project:
        _quiet(api.delete_project, project_id)


@pytest.fixture
def sctx(tenant):
    """场景内共享状态；结束后尽力清理本场景创建的数据工厂与环境。"""
    state = {
        "api": tenant["api"],
        "project_id": tenant["project_id"],
        "factories": [],
        "environments": [],
        "status": None,
    }
    yield state
    api, project_id = state["api"], state["project_id"]
    for env_id in reversed(state["environments"]):
        _quiet(api.update_env, project_id, env_id, {"name": _unique("cleanup"), "dataFactoryIds": []})
        _quiet(api.delete_env, project_id, env_id)
    for factory_id in reversed(state["factories"]):
        _quiet(api.delete_factory, project_id, factory_id)


# --------------------------------------------------------------------------- 复用动作

def _create_factory(sctx: dict, body: dict) -> dict:
    resp = sctx["api"].create_factory(sctx["project_id"], body)
    sctx["status"] = resp.status_code
    assert resp.status_code == 201, (
        f"创建数据工厂失败：status={resp.status_code} body={_body_text(resp)}"
    )
    factory = _payload(resp)
    sctx["factory"] = factory
    sctx["factory_body"] = body
    sctx["factories"].append(factory["id"])
    return factory


def _preview(sctx: dict, page: int, size: int) -> None:
    resp = sctx["api"].preview_rows(sctx["project_id"], sctx["factory"]["id"], page=page, size=size)
    sctx["status"] = resp.status_code
    sctx["preview"] = _payload(resp)


# --------------------------------------------------------------------------- Given

@given("我已登录且以项目管理员身份准备好测试项目")
def _given_ready(sctx):
    assert sctx["api"].token, "缺少登录令牌：登录未成功"
    assert sctx["project_id"], "缺少可用项目 ID"


@given("我已创建一个包含固定列与序列列的数据工厂")
def _given_factory_for_edit(sctx):
    _create_factory(sctx, {
        "name": _unique("df-edit"),
        "columns": [
            {"name": "env_name", "type": "fixed", "value": "staging"},
            _sequence_column(SEQ_COLUMN, start=1, end=3, pad=3, prefix="CASE-"),
        ],
    })


@given("我创建了一个包含序列列与敏感列、序列区间为 1..5、补零宽度为 4 的数据工厂")
def _given_factory_with_rows(sctx):
    _create_factory(sctx, {
        "name": _unique("df-rows"),
        "columns": [
            _sequence_column(SEQ_COLUMN, start=1, end=5, pad=4, prefix=SEQ_PREFIX),
            {"name": SECRET_COLUMN, "type": "fixed", "secret": True, "value": _unique("token")},
        ],
    })


# --------------------------------------------------------------------------- When

@when("提交一个包含固定列、序列列与敏感列的数据工厂定义")
def _when_create_factory(sctx):
    _create_factory(sctx, {
        "name": _unique("df-create"),
        "columns": [
            {"name": "env_name", "type": "fixed", "value": "staging"},
            _sequence_column(SEQ_COLUMN, start=1, end=5, pad=4, prefix=SEQ_PREFIX),
            {"name": SECRET_COLUMN, "type": "fixed", "secret": True, "value": _unique("token")},
        ],
    })


@when("把该数据工厂整体改为单列固定值定义")
def _when_update_factory(sctx):
    factory = sctx["factory"]
    body = {
        "name": f'{factory["name"]}-v2',
        "columns": [{"name": "env_name", "type": "fixed", "value": "prod"}],
    }
    resp = sctx["api"].update_factory(sctx["project_id"], factory["id"], body)
    sctx["status"] = resp.status_code
    if resp.content:
        sctx["factory"] = _payload(resp)
        sctx["factory_body"] = body


@when("我把该数据工厂关联到一个新建的接口测试环境")
def _when_bind_environment(sctx):
    body = {"name": _unique("bdd-env"), "dataFactoryIds": [sctx["factory"]["id"]]}
    resp = sctx["api"].create_env(sctx["project_id"], body)
    sctx["status"] = resp.status_code
    if resp.status_code == 201:
        env = _payload(resp)
        sctx["env"] = env
        sctx["environments"].append(env["id"])


@when("我请求删除该数据工厂")
def _when_delete_factory(sctx):
    resp = sctx["api"].delete_factory(sctx["project_id"], sctx["factory"]["id"])
    sctx["status"] = resp.status_code
    sctx["last_error"] = _payload(resp).get("error")


@when("我解除环境关联后再次请求删除该数据工厂")
def _when_unbind_then_delete(sctx):
    env = sctx["env"]
    # 环境删除是软删，关联行需通过「更新环境 dataFactoryIds=[]」解除
    unbound = sctx["api"].update_env(sctx["project_id"], env["id"],
                                    {"name": env["name"], "dataFactoryIds": []})
    assert unbound.status_code == 200, (
        f"解除环境关联失败：status={unbound.status_code} body={_body_text(unbound)}"
    )
    removed = sctx["api"].delete_env(sctx["project_id"], env["id"])
    assert removed.status_code == 204, (
        f"删除环境失败：status={removed.status_code} body={_body_text(removed)}"
    )
    if env["id"] in sctx["environments"]:
        sctx["environments"].remove(env["id"])
    resp = sctx["api"].delete_factory(sctx["project_id"], sctx["factory"]["id"])
    sctx["status"] = resp.status_code


@when("以每页 2 行请求该数据工厂首页（page=0）的数据行")
def _when_preview_first_page(sctx):
    _preview(sctx, page=0, size=2)


@when("以每页 2 行请求该数据工厂第 3 页（page=2）的数据行")
def _when_preview_third_page(sctx):
    _preview(sctx, page=2, size=2)


@when("以超出上限的每页条数（size=999）请求数据行")
def _when_preview_oversize_page(sctx):
    _preview(sctx, page=0, size=999)


# --------------------------------------------------------------------------- Then

@then(parsers.parse("接口响应状态码为 {expected:d}"))
def _then_status(sctx, expected):
    assert sctx["status"] == expected, (
        f"期望状态码 {expected}，实际 {sctx['status']}；响应内容："
        f"{sctx.get('last_error') or sctx.get('preview') or sctx.get('factory')}"
    )


@then("返回的数据工厂名称与提交的名称一致")
def _then_factory_name(sctx):
    assert sctx["factory"]["name"] == sctx["factory_body"]["name"], (
        f"名称不一致：{sctx['factory'].get('name')} vs {sctx['factory_body']['name']}"
    )


@then("返回的列定义中固定列与带补零的序列列与提交的一致")
def _then_columns(sctx):
    columns = sctx["factory"]["columns"]
    names = [col["name"] for col in columns]
    assert names == ["env_name", SEQ_COLUMN, SECRET_COLUMN], f"列顺序/列名不符合预期：{columns}"
    by_name = {col["name"]: col for col in columns}
    fixed = by_name["env_name"]
    assert fixed["type"] == "fixed" and fixed["value"] == "staging", f"固定列不符合预期：{fixed}"
    seq = by_name[SEQ_COLUMN]
    assert seq["type"] == "sequence", f"序列列类型不符合预期：{seq}"
    assert (seq["start"], seq["end"], seq["pad"], seq["prefix"]) == (1, 5, 4, SEQ_PREFIX), (
        f"序列列规则不符合预期：{seq}"
    )


@then("返回的敏感列只声明类型不返回生成规则")
def _then_secret_column(sctx):
    column = {col["name"]: col for col in sctx["factory"]["columns"]}[SECRET_COLUMN]
    assert column["secret"] is True, f"敏感列未标记 secret：{column}"
    assert column["type"] == "fixed", f"敏感列类型不符合预期：{column}"
    assert column.get("value") in (None, ""), f"敏感列不得回传生成规则/取值：{column}"


@then("返回的数据工厂行数按序列区间生成为 5")
def _then_row_count(sctx):
    assert sctx["factory"]["rowCount"] == 5, (
        f"期望按序列区间 1..5 生成 5 行，实际 {sctx['factory'].get('rowCount')}"
    )


@then("用响应中的数据工厂 ID 查询详情能得到同一份列定义")
def _then_detail_matches(sctx):
    factory = sctx["factory"]
    resp = sctx["api"].get_factory(sctx["project_id"], factory["id"])
    assert resp.status_code == 200, f"查询数据工厂详情失败：status={resp.status_code}"
    detail = _payload(resp)
    assert detail["id"] == factory["id"]
    assert [col["name"] for col in detail["columns"]] == [col["name"] for col in factory["columns"]]
    assert detail["rowCount"] == factory["rowCount"]


@then(parsers.parse('提交列名以数字开头的定义会被拒绝并提示 "{expected}"'))
def _then_invalid_column_rejected(sctx, expected):
    resp = sctx["api"].create_factory(sctx["project_id"], {
        "name": _unique("df-invalid"),
        "columns": [{"name": "1bad_name", "type": "fixed", "value": "x"}],
    })
    assert resp.status_code == 400, (
        f"期望列名非法返回 400，实际 {resp.status_code} body={_body_text(resp)}"
    )
    error = str(_payload(resp).get("error") or "")
    assert expected in error, f"错误信息应包含 {expected!r}，实际 {error!r}"


@then("该数据工厂的行数变为 1")
def _then_updated_row_count(sctx):
    factory = sctx["factory"]
    assert factory["rowCount"] == 1, f"改单列固定值后应只有 1 行，实际 {factory.get('rowCount')}"
    assert [col["name"] for col in factory["columns"]] == ["env_name"], (
        f"列定义未整体覆盖：{factory.get('columns')}"
    )
    assert factory["name"] == sctx["factory_body"]["name"], (
        f"名称未更新：{factory.get('name')} vs {sctx['factory_body']['name']}"
    )


@then(parsers.parse('响应错误信息包含 "{fragment}"'))
def _then_error_contains(sctx, fragment):
    error = sctx.get("last_error") or ""
    assert fragment in error, f"错误信息应包含 {fragment!r}，实际 {error!r}"


@then(parsers.parse("删除响应状态码为 {expected:d}"))
def _then_delete_status(sctx, expected):
    assert sctx["status"] == expected, (
        f"删除期望状态码 {expected}，实际 {sctx['status']}；错误信息：{sctx.get('last_error')}"
    )


@then("再次查询该数据工厂返回 404")
def _then_get_after_delete_404(sctx):
    resp = sctx["api"].get_factory(sctx["project_id"], sctx["factory"]["id"])
    assert resp.status_code == 404, (
        f"已删除的数据工厂应返回 404，实际 {resp.status_code} body={_body_text(resp)}"
    )


@then("预览响应状态码为 200")
def _then_preview_ok(sctx):
    assert sctx["status"] == 200, f"预览数据行失败：status={sctx['status']}"


@then(parsers.parse("预览响应的总行数为 {total:d} 且回显 page={page:d}、size={size:d}"))
def _then_preview_meta(sctx, total, page, size):
    preview = sctx["preview"]
    assert preview["total"] == total, f"总行数不符合预期：{preview.get('total')}"
    assert preview["page"] == page, f"page 回显不符合预期：{preview.get('page')}"
    assert preview["size"] == size, f"size 回显不符合预期：{preview.get('size')}"


@then('首页返回 2 行且行号为 0、1，序列值为 "QA-0001" 与 "QA-0002"')
def _then_first_page_rows(sctx):
    rows = sctx["preview"]["rows"]
    assert [row["rowNo"] for row in rows] == [0, 1], f"行号不符合预期：{rows}"
    assert [row[SEQ_COLUMN] for row in rows] == ["QA-0001", "QA-0002"], (
        f"序列值不符合预期：{rows}"
    )


@then('敏感列的预览取值为掩码 "***"')
def _then_secret_masked(sctx):
    rows = sctx["preview"]["rows"]
    assert rows, "预览未返回任何数据行"
    for row in rows:
        assert row[SECRET_COLUMN] == MASK, f"敏感列未掩码：{row}"


@then('第 3 页只返回 1 行且行号为 4，序列值为 "QA-0005"')
def _then_third_page_rows(sctx):
    rows = sctx["preview"]["rows"]
    assert len(rows) == 1, f"第 3 页应只剩 1 行，实际 {rows}"
    assert rows[0]["rowNo"] == 4, f"行号不符合预期：{rows[0]}"
    assert rows[0][SEQ_COLUMN] == "QA-0005", f"序列值不符合预期：{rows[0]}"


@then("预览响应的每页条数被限制为 200")
def _then_size_clamped(sctx):
    preview = sctx["preview"]
    assert preview["size"] == 200, f"size 应被夹到 200，实际 {preview.get('size')}"
    assert preview["total"] == 5, f"总行数不符合预期：{preview.get('total')}"
    assert len(preview["rows"]) == 5, f"首页应返回全部 5 行，实际 {len(preview['rows'])}"