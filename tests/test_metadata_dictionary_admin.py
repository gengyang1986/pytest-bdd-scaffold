"""元数据字典（metadata）分类读取与 sysadmin 增删改 BDD 步骤。

契约来源（源仓 backend_web / main）：
  src/main/java/com/lambdatest/app/controller/MetadataController.java
  src/main/java/com/lambdatest/app/service/MetadataAdminSupport.java
    GET    /api/metadata?category=<category>      需登录；只返回 status=active，字段 id/category/itemName/itemValue/itemDesc
    GET    /api/metadata/admin?page&size&keyword  sysadmin；返回 {content,total,page,size}
    POST   /api/metadata/admin                    sysadmin；200 + 落库对象，status 缺省 active
    PUT    /api/metadata/admin/{id}               sysadmin；200 + 更新后对象；不存在 404
    DELETE /api/metadata/admin/{id}               sysadmin；204；不存在 404
  鉴权：请求头 satoken = 登录返回的 access_token；写接口仅 sysadmin。

环境变量（在「环境管理」配置，本文件不写默认 URL/账号/Token）：
  API_BASE_URL 或 BASE_URL：被测服务地址
  ADMIN_TOKEN：sysadmin 角色的登录态 access_token（只读场景可用 API_TOKEN 兜底）
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "metadata-dictionary-admin.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

DICT_PATH = "/api/metadata"
ADMIN_PATH = "/api/metadata/admin"
TOKEN_HEADER = "satoken"
ITEM_FIELDS = ("id", "category", "itemName", "itemValue", "itemDesc")


# ==================== 环境与 fixture ====================

def _base_url() -> str:
    value = env.get("API_BASE_URL") or env.get("BASE_URL")
    if not value:
        pytest.skip("缺少环境变量 API_BASE_URL / BASE_URL：请在「环境管理」配置被测服务地址")
    return value.rstrip("/")


def _token() -> str:
    value = env.get("ADMIN_TOKEN") or env.get("API_TOKEN")
    if not value:
        pytest.skip("缺少环境变量 ADMIN_TOKEN（sysadmin 登录态 access_token）：请在「环境管理」配置")
    return value


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


@pytest.fixture()
def api() -> ApiClient:
    return ApiClient(base_url=_base_url())


@pytest.fixture()
def ctx(api):
    """场景内共享状态；场景结束清理本次创建的字典项，保证可重复执行。"""
    state = {"token": _token(), "created_ids": []}
    state["headers"] = {TOKEN_HEADER: state["token"]}
    yield state
    for item_id in state["created_ids"]:
        try:
            api.delete(f"{ADMIN_PATH}/{item_id}", headers=state["headers"], timeout=20)
        except Exception:  # 清理失败不影响用例结论
            pass


# ==================== 通用辅助 ====================

def _request(api, ctx, method, path, **kwargs):
    resp = api.request(method, path, headers=ctx["headers"], **kwargs)
    ctx["response"] = resp
    return resp


def _body(ctx):
    resp = ctx.get("response")
    assert resp is not None, "尚未发起接口请求"
    try:
        return resp.json()
    except ValueError:
        raise AssertionError(f"响应不是合法 JSON：status={resp.status_code} text={resp.text[:300]}")


def _create_item(api, ctx, category, item_name, item_value, item_desc, status="active"):
    payload = {
        "category": category,
        "itemName": item_name,
        "itemValue": item_value,
        "itemDesc": item_desc,
        "status": status,
    }
    resp = _request(api, ctx, "POST", ADMIN_PATH, json=payload)
    assert resp.status_code == 200, (
        f"前置新增字典项失败：status={resp.status_code} body={resp.text[:300]}"
    )
    body = _body(ctx)
    assert body.get("id") is not None, f"新增字典项未返回 id：{body}"
    ctx["created_ids"].append(body["id"])
    body["_request"] = payload
    return body


# ==================== Given ====================

@given("我用管理员令牌连接元数据字典管理接口")
def _given_admin_connected(api, ctx):
    resp = _request(api, ctx, "GET", ADMIN_PATH, params={"page": 0, "size": 1})
    assert resp.status_code == 200, (
        f"管理员令牌访问 {ADMIN_PATH} 期望 200，实际 {resp.status_code}；"
        "请确认 ADMIN_TOKEN 是 sysadmin 角色的登录态 access_token"
    )


@given(parsers.parse("我在一个随机字典分类下准备 {active_count:d} 个启用中的字典项和 {inactive_count:d} 个停用的字典项"))
def _given_prepared_items(api, ctx, active_count, inactive_count):
    category = f"qa_meta_{_suffix()}"
    ctx["category"] = category
    prepared = {"active": [], "inactive": []}
    for index in range(active_count):
        prepared["active"].append(
            _create_item(
                api, ctx, category,
                f"{category}_opt{index}", f"value_{index}", f"启用的下拉候选 {index}",
            )
        )
    for index in range(inactive_count):
        prepared["inactive"].append(
            _create_item(
                api, ctx, category,
                f"{category}_off{index}", f"off_{index}", f"停用的下拉候选 {index}",
                status="inactive",
            )
        )
    ctx["prepared"] = prepared


@given("我使用一个随机字典分类")
def _given_random_category(ctx):
    ctx["category"] = f"qa_meta_{_suffix()}"


@given("我在随机字典分类下新增一个启用中的字典项")
def _given_item_for_edit(api, ctx):
    category = ctx.get("category") or f"qa_meta_{_suffix()}"
    ctx["category"] = category
    ctx["created_item"] = _create_item(
        api, ctx, category,
        f"{category}_edit", f"v_{_suffix()}", "待编辑的字典项",
    )


# ==================== When ====================

@when("我按该分类查询字典项")
def _when_query_by_category(api, ctx):
    _request(api, ctx, "GET", DICT_PATH, params={"category": ctx["category"]})


@when("我新增一个启用中的字典项")
def _when_create_item(api, ctx):
    category = ctx["category"]
    ctx["created_item"] = _create_item(
        api, ctx, category,
        f"{category}_opt", f"v_{_suffix()}", "QA 下拉候选",
    )


@when("我编辑该字典项的名称、值与描述")
def _when_update_item(api, ctx):
    created = ctx["created_item"]
    suffix = _suffix()
    ctx["updated"] = {
        "category": created["category"],
        "itemName": f"{created['itemName']}_{suffix}",
        "itemValue": f"updated_{suffix}",
        "itemDesc": f"已更新的描述 {suffix}",
    }
    _request(api, ctx, "PUT", f"{ADMIN_PATH}/{created['id']}", json=ctx["updated"])


@when("我删除该字典项")
def _when_delete_item(api, ctx):
    _request(api, ctx, "DELETE", f"{ADMIN_PATH}/{ctx['created_item']['id']}")


@when("我再次删除该字典项")
def _when_delete_item_again(api, ctx):
    _request(api, ctx, "DELETE", f"{ADMIN_PATH}/{ctx['created_item']['id']}")


# ==================== Then ====================

@then(parsers.parse("接口响应状态码为 {expected:d}"))
def _then_status(ctx, expected):
    resp = ctx.get("response")
    assert resp is not None, "尚未发起接口请求"
    assert resp.status_code == expected, (
        f"期望状态码 {expected}，实际 {resp.status_code}；响应：{resp.text[:300]}"
    )


@then(parsers.parse("返回的字典项只包含该分类下启用中的 {count:d} 个项"))
def _then_only_active_items(ctx, count):
    items = _body(ctx)
    assert isinstance(items, list), f"按分类查询应返回数组，实际 {type(items).__name__}: {items}"
    expected_names = {item["itemName"] for item in ctx["prepared"]["active"]}
    actual_names = {item.get("itemName") for item in items}
    assert len(items) == count, f"期望 {count} 个启用项，实际 {len(items)} 个：{actual_names}"
    assert actual_names == expected_names, f"启用项名称不一致，期望 {expected_names}，实际 {actual_names}"
    assert {item.get("category") for item in items} == {ctx["category"]}, f"返回了其它分类的字典项：{items}"


@then("每个字典项都带有 id、category、itemName、itemValue、itemDesc 字段")
def _then_item_fields(ctx):
    items = _body(ctx)
    assert items, "字典查询结果为空，无法校验字段"
    for item in items:
        missing = [field for field in ITEM_FIELDS if field not in item]
        assert not missing, f"字典项缺少字段 {missing}：{item}"


@then("停用的字典项不会出现在下拉候选中")
def _then_inactive_not_listed(ctx):
    items = _body(ctx)
    actual_names = {item.get("itemName") for item in items}
    inactive_names = {item["itemName"] for item in ctx["prepared"]["inactive"]}
    leaked = actual_names & inactive_names
    assert not leaked, f"停用字典项不应出现在下拉候选：{leaked}"


@then("新增结果中的分类、名称、值与状态与请求一致")
def _then_created_matches_request(ctx):
    body = _body(ctx)
    payload = ctx["created_item"]["_request"]
    assert payload["status"] == "active", f"新增请求未标记为启用状态：{payload}"
    for key in ("category", "itemName", "itemValue"):
        assert body.get(key) == payload[key], f"新增结果 {key} 期望 {payload[key]!r}，实际 {body.get(key)!r}"
    assert body.get("status") == "active", f"新增结果 status 期望 active，实际 {body.get('status')!r}"


@then("按该分类查询字典项可以看到刚新增的项")
def _then_dropdown_contains_created(api, ctx):
    resp = _request(api, ctx, "GET", DICT_PATH, params={"category": ctx["category"]})
    assert resp.status_code == 200, f"按分类查询字典项期望 200，实际 {resp.status_code}；{resp.text[:300]}"
    items = _body(ctx)
    created = ctx["created_item"]
    matched = [item for item in items if item.get("id") == created["id"]]
    assert matched, f"下拉候选中未找到刚新增的字典项 id={created['id']}；实际返回：{items}"
    assert matched[0].get("itemName") == created["itemName"], f"下拉候选中 itemName 不一致：{matched[0]}"
    assert matched[0].get("itemValue") == created["itemValue"], f"下拉候选中 itemValue 不一致：{matched[0]}"


@then("管理端按名称搜索可以命中刚新增的项")
def _then_admin_search_hits_created(api, ctx):
    created = ctx["created_item"]
    resp = _request(
        api, ctx, "GET", ADMIN_PATH,
        params={"page": 0, "size": 100, "keyword": created["itemName"]},
    )
    assert resp.status_code == 200, f"管理端搜索期望 200，实际 {resp.status_code}；{resp.text[:300]}"
    page = _body(ctx)
    ids = [row.get("id") for row in page.get("content", [])]
    assert created["id"] in ids, f"管理端关键字搜索未命中新增项 id={created['id']}；返回 {ids}"


@then("编辑结果中的名称、值与描述已更新")
def _then_update_result(ctx):
    body = _body(ctx)
    expected = ctx["updated"]
    for key in ("itemName", "itemValue", "itemDesc"):
        assert body.get(key) == expected[key], f"编辑后 {key} 期望 {expected[key]!r}，实际 {body.get(key)!r}"
    assert body.get("id") == ctx["created_item"]["id"], "编辑后字典项 id 发生变化"
    assert body.get("category") == ctx["category"], f"编辑后分类被意外修改：{body.get('category')!r}"


@then("按该分类查询字典项返回的是更新后的名称与值")
def _then_dropdown_reflects_update(api, ctx):
    resp = _request(api, ctx, "GET", DICT_PATH, params={"category": ctx["category"]})
    assert resp.status_code == 200, f"按分类查询字典项期望 200，实际 {resp.status_code}；{resp.text[:300]}"
    items = _body(ctx)
    item_id = ctx["created_item"]["id"]
    matched = [item for item in items if item.get("id") == item_id]
    assert matched, f"下拉候选中找不到被编辑的字典项 id={item_id}；实际 {items}"
    assert matched[0].get("itemName") == ctx["updated"]["itemName"], f"下拉候选 itemName 未更新：{matched[0]}"
    assert matched[0].get("itemValue") == ctx["updated"]["itemValue"], f"下拉候选 itemValue 未更新：{matched[0]}"


@then("按该分类查询字典项不再包含该字典项")
def _then_dropdown_excludes_deleted(api, ctx):
    resp = _request(api, ctx, "GET", DICT_PATH, params={"category": ctx["category"]})
    assert resp.status_code == 200, f"按分类查询字典项期望 200，实际 {resp.status_code}；{resp.text[:300]}"
    items = _body(ctx)
    item_id = ctx["created_item"]["id"]
    ids = [item.get("id") for item in items]
    assert item_id not in ids, f"删除后下拉候选仍包含该字典项 id={item_id}：{items}"
