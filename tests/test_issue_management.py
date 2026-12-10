"""问题单管理 BDD 步骤（pytest-bdd + requests）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/IssueController.java
  src/main/java/com/lambdatest/app/service/IssueService.java
  src/main/java/com/lambdatest/app/entitytag/EntityTagService.java
  测试仓 openapi/backend_web.yaml（tags: issues）

环境变量（全部来自「环境管理」，代码里不写默认地址/账号/令牌）：
  API_BASE_URL（或 UI_BASE_URL）      后端接口根地址
  API_USERNAME / API_PASSWORD         或 API_TOKEN  登录态
  PROJECT_ID                          可选，缺省时从当前可见的问题单自动探测
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support.env import get as env_get
from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

# 基于当前文件位置解析 feature 路径，避免工作目录不同导致的 FileNotFoundError
FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "issue-management.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTO_HEADERS = {"Content-Type": "application/x-protobuf", "Accept": "application/x-protobuf"}
ISSUE_NO_PATTERN = re.compile(r"^DTS-(\d{8})-(\d{5})$")
SHANGHAI = timezone(timedelta(hours=8))


# ==================== fixtures ====================

@pytest.fixture(scope="session")
def base_api() -> str:
    """接口根地址（已含 /api）只从环境变量读取。"""
    try:
        return api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))


def _new_client(base_api: str, token: str | None = None) -> ApiClient:
    session = requests.Session()
    headers = {"Accept": "application/json"}
    if token:
        headers["satoken"] = token
    session.headers.update(headers)
    return ApiClient(base_url=base_api, session=session)


def _login(client: ApiClient, username: str, password: str):
    """POST /api/auth/login（protobuf）→ (access_token, userId)。"""
    resp = client.post("/auth/login", data=pb.encode_message({1: username, 2: password}), headers=PROTO_HEADERS)
    if resp.status_code == 401:
        pytest.skip("接口账号登录失败（401）：请检查环境管理中的 API_USERNAME / API_PASSWORD")
    assert resp.status_code == 200, f"登录失败：{resp.status_code} {resp.text[:200]}"
    parsed = pb.parse_auth_response(resp.content)
    token = parsed["tokens"]["access_token"]
    assert token, "登录响应未返回 access_token"
    return token, parsed["user"]["id"]


@pytest.fixture(scope="session")
def auth(base_api):
    """登录态与当前用户 id：账号/令牌一律来自环境变量。"""
    token = env_get("API_TOKEN") or env_get("TEST_TOKEN") or env_get("ISSUE_API_TOKEN")
    if token:
        probe = _new_client(base_api, token)
        resp = probe.get("/auth/current", headers={"Accept": "application/x-protobuf"})
        if resp.status_code != 200:
            pytest.skip("API_TOKEN 不可用（/auth/current 非 200）：请在环境管理中更新令牌")
        return {"token": token, "user_id": pb.parse_user_info(resp.content)["id"]}
    username = env_get("API_USERNAME") or env_get("TEST_USERNAME") or env_get("ISSUE_API_USERNAME")
    password = env_get("API_PASSWORD") or env_get("TEST_PASSWORD") or env_get("ISSUE_API_PASSWORD")
    if not (username and password):
        pytest.skip("缺少接口账号：请在环境管理中配置 API_USERNAME/API_PASSWORD（或 API_TOKEN）")
    token, user = _login(_new_client(base_api), username, password)
    assert user > 0, f"登录响应未返回有效用户 id：{user}"
    return {"token": token, "user_id": user}


@pytest.fixture(scope="session")
def client(base_api, auth) -> ApiClient:
    return _new_client(base_api, auth["token"])


@pytest.fixture(scope="session")
def user_id(auth) -> int:
    return auth["user_id"]


@pytest.fixture(scope="session")
def project_id(client) -> int:
    """项目上下文：优先环境变量，否则用当前可见问题单自动探测（保证当前用户是项目成员）。"""
    configured = env_get("PROJECT_ID") or env_get("TEST_PROJECT_ID")
    if configured:
        return int(configured)
    resp = client.get("/issues", params={"size": 1})
    assert resp.status_code == 200, f"问题单列表不可用：{resp.status_code} {resp.text[:200]}"
    for row in resp.json().get("content") or []:
        if row.get("projectId"):
            return int(row["projectId"])
    pytest.skip("无法自动确定项目：请在环境管理中配置 PROJECT_ID（或先在该项目下创建至少一个问题单）")


@pytest.fixture
def ctx() -> dict:
    """场景内共享数据（每个场景一份）。"""
    return {}


# ==================== 公共工具 ====================

def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _create_issue(client: ApiClient, project_id: int, owner_id: int, **fields) -> dict:
    payload = {"projectId": project_id, "assigneeId": owner_id, "title": f"[BDD]{_unique('问题单')}"}
    payload.update(fields)
    resp = client.post("/issues", json=payload)
    assert resp.status_code == 201, f"新建问题单失败：{resp.status_code} {resp.text[:300]}"
    body = resp.json()
    assert body.get("id"), f"新建问题单响应缺少 id：{body}"
    return body


def _update_issue(client: ApiClient, issue_id: int, **fields) -> dict:
    resp = client.put(f"/issues/{issue_id}", json=fields)
    assert resp.status_code == 200, f"编辑问题单失败：{resp.status_code} {resp.text[:300]}"
    return resp.json()


def _list_issues(client: ApiClient, project_id: int, **params) -> dict:
    query = {"projectId": project_id, "page": 0, "size": 50}
    query.update({k: v for k, v in params.items() if v is not None})
    resp = client.get("/issues", params=query)
    assert resp.status_code == 200, f"问题单列表查询失败（{params}）：{resp.status_code} {resp.text[:300]}"
    body = resp.json()
    for key in ("content", "total", "page", "size"):
        assert key in body, f"列表响应缺少字段 {key}：{body}"
    return body


def _ids(page: dict) -> set:
    return {row["id"] for row in page.get("content") or []}


def _put_tags(client: ApiClient, issue_id: int, tags) -> dict:
    resp = client.put(f"/issues/{issue_id}/tags", json={"tags": list(tags)})
    assert resp.status_code == 200, f"覆盖问题单标签失败：{resp.status_code} {resp.text[:300]}"
    return resp.json()


def _get_tags(client: ApiClient, issue_id: int) -> list:
    resp = client.get(f"/issues/{issue_id}/tags")
    assert resp.status_code == 200, f"读取问题单标签失败：{resp.status_code} {resp.text[:300]}"
    return resp.json()


def _dictionary(client: ApiClient, category: str) -> list:
    """GET /api/metadata?category=… 返回启用中的字典项名称（itemName）。"""
    resp = client.get("/metadata", params={"category": category})
    assert resp.status_code == 200, f"读取字典 {category} 失败：{resp.status_code} {resp.text[:300]}"
    return [item.get("itemName") for item in resp.json() if item.get("itemName")]


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


# ==================== 场景 1：新建问题单 ====================

@when("我在项目中新建一个问题单且不指定问题提出人")
def _when_create_issue_without_reporter(client, project_id, user_id, ctx):
    marker = _unique("编号默认")
    ctx["marker"] = marker
    ctx["created"] = _create_issue(client, project_id, user_id, title=f"[BDD]{marker}")


@then('新建问题单返回的问题单号应符合 "DTS-YYYYMMDD-NNNNN" 格式')
def _then_issue_no_format(ctx):
    issue_no = str(ctx["created"].get("issueNo") or "")
    matched = ISSUE_NO_PATTERN.match(issue_no)
    assert matched, f"问题单号格式不符（期望 DTS-YYYYMMDD-NNNNN）：{issue_no!r}"
    today = datetime.now(SHANGHAI).strftime("%Y%m%d")
    assert matched.group(1) == today, f"问题单号日期段应为今天 {today}，实际 {issue_no!r}"


@then("新建问题单的问题提出人应默认为当前登录用户")
def _then_reporter_defaults_to_current_user(ctx, user_id):
    created = ctx["created"]
    assert created.get("createdBy") == user_id, f"createdBy 应为当前用户 {user_id}：{created}"
    assert created.get("reporterId") == user_id, (
        f"未指定提出人时应兜底为当前用户 {user_id}，实际 {created.get('reporterId')!r}"
    )


@then("我可以按问题单号查到该问题单")
def _then_fetch_by_issue_no(client, ctx):
    created = ctx["created"]
    resp = client.get(f"/issues/by-no/{created['issueNo']}")
    assert resp.status_code == 200, f"按问题单号查询失败：{resp.status_code} {resp.text[:300]}"
    assert resp.json().get("id") == created["id"], f"按问题单号查到的记录不匹配：{resp.text[:300]}"


# ==================== 场景 2：多条件筛选 ====================

@given("我已创建一个高严重程度的待修复问题单与一个低严重程度的问题单")
def _given_two_issues_for_filters(client, project_id, user_id, ctx):
    tags = _dictionary(client, "issue_tag")
    if not tags:
        pytest.skip("字典 issue_tag 为空：请先在元数据中配置可用的问题单标签")
    priorities = _dictionary(client, "work_priority")
    if len(priorities) < 2:
        pytest.skip("字典 work_priority 少于 2 项：无法区分优先级筛选")
    suffix = _unique("筛选")
    fix_high, fix_low = f"fix-high-{suffix}", f"fix-low-{suffix}"
    high = _create_issue(client, project_id, user_id, title=f"[BDD]高严重程度-{suffix}", severity="high",
                         status="open", priority=priorities[0], fixVersion=fix_high, testOwnerId=user_id)
    low = _create_issue(client, project_id, user_id, title=f"[BDD]低严重程度-{suffix}", severity="low",
                        status="in_progress", priority=priorities[1], fixVersion=fix_low)
    tag = tags[0]
    for issue in (high, low):
        _put_tags(client, issue["id"], [tag])
    ctx.update({
        "suffix": suffix, "tag": tag,
        "high": high, "low": low,
        "fix_high": fix_high, "fix_low": fix_low,
        "p_high": priorities[0], "p_low": priorities[1],
    })


@when("我按状态、严重程度、优先级、责任人、测试责任人、修复版本与标签筛选问题单")
def _when_filter_issues(client, project_id, user_id, ctx):
    q = ctx["suffix"]
    tag = ctx["tag"]
    cases = {
        "status_open": ({"status": "open"}, lambda row: row.get("status") == "open"),
        "status_in_progress": ({"status": "in_progress"}, lambda row: row.get("status") == "in_progress"),
        "severity_high": ({"severity": "high"}, lambda row: row.get("severity") == "high"),
        "severity_low": ({"severity": "low"}, lambda row: row.get("severity") == "low"),
        "priority_high": ({"priority": ctx["p_high"]}, lambda row: row.get("priority") == ctx["p_high"]),
        "priority_low": ({"priority": ctx["p_low"]}, lambda row: row.get("priority") == ctx["p_low"]),
        "owner": ({"owner": user_id},
                  lambda row: row.get("assigneeId") == user_id or row.get("testOwnerId") == user_id),
        "test_owner": ({"testOwner": user_id}, lambda row: row.get("testOwnerId") == user_id),
        "fix_version_high": ({"fixVersion": ctx["fix_high"]}, lambda row: row.get("fixVersion") == ctx["fix_high"]),
        "fix_version_low": ({"fixVersion": ctx["fix_low"]}, lambda row: row.get("fixVersion") == ctx["fix_low"]),
        "tags": ({"tags": tag}, lambda row: tag in (row.get("tags") or [])),
    }
    pages = {}
    for name, (params, predicate) in cases.items():
        query = dict(params)
        query["q"] = q
        pages[name] = {"page": _list_issues(client, project_id, **query), "params": params, "predicate": predicate}
    ctx["filter_pages"] = pages
    ctx["expected_hits"] = {
        "status_open": [ctx["high"]["id"]],
        "status_in_progress": [ctx["low"]["id"]],
        "severity_high": [ctx["high"]["id"]],
        "severity_low": [ctx["low"]["id"]],
        "priority_high": [ctx["high"]["id"]],
        "priority_low": [ctx["low"]["id"]],
        "owner": [ctx["high"]["id"], ctx["low"]["id"]],
        "test_owner": [ctx["high"]["id"]],
        "fix_version_high": [ctx["high"]["id"]],
        "fix_version_low": [ctx["low"]["id"]],
        "tags": [ctx["high"]["id"], ctx["low"]["id"]],
    }
    # 严格 AND：任一标签在本项目无使用时结果必为空
    ctx["tag_miss_page"] = _list_issues(client, project_id, q=q, tags=f"{tag},{_unique('不存在标签')}")


@then("每个筛选结果都应只包含满足该筛选条件的问题单")
def _then_each_row_matches_filter(ctx):
    for name, item in ctx["filter_pages"].items():
        for row in item["page"].get("content") or []:
            assert item["predicate"](row), (
                f"筛选 {name}（{item['params']}）返回了不匹配的记录：status={row.get('status')} "
                f"severity={row.get('severity')} priority={row.get('priority')} "
                f"assignee={row.get('assigneeId')} testOwner={row.get('testOwnerId')} "
                f"fixVersion={row.get('fixVersion')} tags={row.get('tags')}"
            )


@then("按状态、严重程度、优先级与修复版本筛选应只命中对应问题单")
def _then_exact_hits(ctx):
    for name in ("status_open", "status_in_progress", "severity_high", "severity_low",
                 "priority_high", "priority_low", "fix_version_high", "fix_version_low"):
        actual = _ids(ctx["filter_pages"][name]["page"])
        expected = set(ctx["expected_hits"][name])
        assert actual == expected, (
            f"筛选 {name}（{ctx['filter_pages'][name]['params']}）期望命中 {expected}，实际 {actual}"
        )


@then("按责任人筛选应同时命中责任人或测试责任人")
def _then_owner_filter(user_id, ctx):
    page = ctx["filter_pages"]["owner"]["page"]
    expected = set(ctx["expected_hits"]["owner"])
    assert _ids(page) == expected, (
        f"按责任人（owner={user_id}）筛选应命中「责任人或测试责任人任一命中」的问题单，"
        f"期望 {expected}，实际 {_ids(page)}"
    )
    for row in page.get("content") or []:
        assert row.get("assigneeId") == user_id or row.get("testOwnerId") == user_id, (
            f"责任人筛选返回了无关记录：{row}"
        )


@then("按测试责任人筛选应只命中测试责任人为该用户的问题单")
def _then_test_owner_filter(user_id, ctx):
    page = ctx["filter_pages"]["test_owner"]["page"]
    expected = set(ctx["expected_hits"]["test_owner"])
    assert _ids(page) == expected, (
        f"按测试责任人（testOwner={user_id}）筛选期望命中 {expected}，实际 {_ids(page)}"
    )
    for row in page.get("content") or []:
        assert row.get("testOwnerId") == user_id, f"测试责任人筛选返回了无关记录：{row}"


@then("按标签取交集筛选时不存在标签应返回空页")
def _then_tag_intersection(ctx):
    page = ctx["filter_pages"]["tags"]["page"]
    expected = set(ctx["expected_hits"]["tags"])
    assert _ids(page) == expected, (
        f"按标签 {ctx['tag']} 筛选期望命中 {expected}，实际 {_ids(page)}"
    )
    for row in page.get("content") or []:
        assert ctx["tag"] in (row.get("tags") or []), f"标签筛选返回了未打该标签的记录：{row}"
    miss = ctx["tag_miss_page"]
    assert miss.get("total") == 0, f"多标签取交集且含不存在标签时应返回空页，实际 total={miss.get('total')}"
    assert (miss.get("content") or []) == [], f"多标签取交集且含不存在标签时应返回空列表，实际 {miss.get('content')}"


# ==================== 场景 3：编辑 + 软删除 ====================

@given("我在项目中新建了一个待编辑的问题单")
def _given_issue_for_edit(client, project_id, user_id, ctx):
    marker = _unique("编辑删除")
    fix_version = f"fix-{marker}"
    created = _create_issue(client, project_id, user_id, title=f"[BDD]{marker}",
                            severity="medium", status="open", fixVersion=fix_version)
    ctx.update({"issue": created, "marker": marker, "fix_version": fix_version})


@when("我修改该问题单的标题与状态")
def _when_update_issue(client, ctx):
    new_title = f"[BDD]已修改-{ctx['marker']}"
    ctx["new_title"] = new_title
    ctx["updated"] = _update_issue(client, ctx["issue"]["id"], title=new_title, status="in_progress",
                                  severity="high", fixVersion=ctx["fix_version"])


@then("问题单详情应返回修改后的标题与状态")
def _then_detail_reflects_update(client, ctx):
    resp = client.get(f"/issues/{ctx['issue']['id']}")
    assert resp.status_code == 200, f"读取问题单详情失败：{resp.status_code} {resp.text[:300]}"
    body = resp.json()
    assert body.get("title") == ctx["new_title"], f"标题未更新：{body.get('title')!r}"
    assert body.get("status") == "in_progress", f"状态未更新：{body.get('status')!r}"
    assert body.get("severity") == "high", f"严重程度未更新：{body.get('severity')!r}"
    assert body.get("issueNo") == ctx["issue"]["issueNo"], f"编辑不应改变问题单号：{body.get('issueNo')!r}"


@when("我删除该问题单")
def _when_delete_issue(client, ctx):
    resp = client.delete(f"/issues/{ctx['issue']['id']}")
    assert resp.status_code == 200, f"删除问题单失败：{resp.status_code} {resp.text[:300]}"


@then("按问题单号查询应返回不存在")
def _then_by_no_returns_404(client, ctx):
    issue = ctx["issue"]
    resp = client.get(f"/issues/by-no/{issue['issueNo']}")
    assert resp.status_code == 404, (
        f"软删除后按问题单号应返回 404（不泄露存在性），实际 {resp.status_code} {resp.text[:200]}"
    )


@then("问题单列表应不再包含该问题单")
def _then_list_excludes_deleted(client, project_id, ctx):
    issue = ctx["issue"]
    page = _list_issues(client, project_id, q=ctx["marker"])
    assert issue["id"] not in _ids(page), f"软删除后列表仍包含该问题单：{issue['id']}"


# ==================== 场景 4：评论区 ====================

@given("我在项目中新建了一个问题单用于评论")
def _given_issue_for_comment(client, project_id, user_id, ctx):
    ctx["issue"] = _create_issue(client, project_id, user_id, title=f"[BDD]评论-{_unique('评论')}")


@when("我在该问题单下发表一条评论并回复该评论")
def _when_add_comment_and_reply(client, ctx):
    issue = ctx["issue"]
    text = f"BDD 评论 {uuid.uuid4().hex[:8]}"
    resp = client.post(f"/issues/{issue['id']}/comments", json={"content": text})
    assert resp.status_code == 201, f"发表评论失败：{resp.status_code} {resp.text[:300]}"
    comment = resp.json()
    assert comment.get("issueId") == issue["id"], f"评论未挂到目标问题单：{comment}"
    assert comment.get("parentId") in (None, 0), f"顶层评论不应带 parentId：{comment}"

    reply_text = f"BDD 回复 {uuid.uuid4().hex[:8]}"
    resp = client.post(f"/issues/{issue['id']}/comments",
                       json={"content": reply_text, "parentId": comment["id"]})
    assert resp.status_code == 201, f"回复评论失败：{resp.status_code} {resp.text[:300]}"
    reply = resp.json()
    assert reply.get("parentId") == comment["id"], f"回复未关联父评论：{reply}"
    ctx.update({"comment": comment, "reply": reply,
                "comment_text": text, "reply_text": reply_text})


@then("评论列表应按时间从旧到新排列")
def _then_comments_ordered(client, ctx):
    issue = ctx["issue"]
    resp = client.get(f"/issues/{issue['id']}/comments")
    assert resp.status_code == 200, f"读取评论列表失败：{resp.status_code} {resp.text[:300]}"
    comments = resp.json()
    ids = [c["id"] for c in comments]
    assert ctx["comment"]["id"] in ids and ctx["reply"]["id"] in ids, f"评论列表缺少刚发表的记录：{ids}"
    assert ids.index(ctx["comment"]["id"]) < ids.index(ctx["reply"]["id"]), (
        f"评论应按旧→新返回，评论应排在回复之前：{ids}"
    )
    stamps = [_parse_dt(c.get("createdAt")) for c in comments]
    if all(stamp is not None for stamp in stamps):
        assert stamps == sorted(stamps), (
            f"评论列表未按 createdAt 升序：{[c.get('createdAt') for c in comments]}"
        )
    ctx["comments"] = comments


@then("回复应关联到被回复的评论")
def _then_reply_parent(ctx, user_id):
    comments = ctx["comments"]
    replies = [c for c in comments if c["id"] == ctx["reply"]["id"]]
    assert replies, f"评论列表中找不到回复：{ctx['reply']['id']}"
    reply = replies[0]
    assert reply.get("parentId") == ctx["comment"]["id"], (
        f"回复应通过 parentId 关联被回复的评论 {ctx['comment']['id']}，实际 {reply.get('parentId')!r}"
    )
    assert reply.get("userId") == user_id, f"回复人应为当前登录用户 {user_id}，实际 {reply.get('userId')!r}"


@then("评论内容应与发表时一致")
def _then_comment_contents(ctx):
    by_id = {c["id"]: c for c in ctx["comments"]}
    assert by_id[ctx["comment"]["id"]].get("content") == ctx["comment_text"], "评论内容与发表时不一致"
    assert by_id[ctx["reply"]["id"]].get("content") == ctx["reply_text"], "回复内容与发表时不一致"


# ==================== 场景 5：标签覆盖 ====================

@given("项目字典中存在可用的问题单标签")
def _given_issue_tag_dictionary(client, ctx):
    tags = _dictionary(client, "issue_tag")
    if not tags:
        pytest.skip("字典 issue_tag 为空：请先在元数据中配置可用的问题单标签")
    ctx["valid_tag"] = tags[0]


@given("我在项目中新建了一个用于打标签的问题单")
def _given_issue_for_tags(client, project_id, user_id, ctx):
    ctx["issue"] = _create_issue(client, project_id, user_id, title=f"[BDD]标签-{_unique('标签')}")


@when("我用字典标签与一个非字典标签覆盖该问题单的标签")
def _when_replace_tags_with_invalid(client, ctx):
    invalid = f"非字典标签-{uuid.uuid4().hex[:8]}"
    ctx["invalid_tag"] = invalid
    ctx["replace_result"] = _put_tags(client, ctx["issue"]["id"], [ctx["valid_tag"], invalid])


@then("该问题单的标签只包含字典内的标签")
def _then_only_dictionary_tag(client, ctx):
    result = ctx["replace_result"]
    assert result.get("issueId") == ctx["issue"]["id"], f"覆盖结果缺少 issueId：{result}"
    assert result.get("tags") == [ctx["valid_tag"]], (
        f"非字典标签应被忽略，只保留字典内的标签 {ctx['valid_tag']!r}，实际 {result.get('tags')}"
    )
    actual = _get_tags(client, ctx["issue"]["id"])
    assert actual == [ctx["valid_tag"]], f"读取到的标签与覆盖结果不一致：{actual}"


@when("我用只含非字典标签的列表再次覆盖该问题单的标签")
def _when_replace_tags_invalid_only(client, ctx):
    ctx["replace_result"] = _put_tags(client, ctx["issue"]["id"], [ctx["invalid_tag"]])


@then("该问题单不再有任何标签")
def _then_tags_cleared(client, ctx):
    result = ctx["replace_result"]
    assert result.get("tags") == [], f"只提交非字典标签时覆盖结果应为空标签：{result}"
    assert _get_tags(client, ctx["issue"]["id"]) == [], "整体覆盖语义下该问题单的标签应已清空"


# ==================== 场景 6：安全发现 / CVE ====================

@given("项目中存在一个由安全扫描发现生成的问题单")
def _given_security_linked_issue(client, project_id, ctx):
    linked, found_page = None, None
    for page_no in range(0, 5):
        page = _list_issues(client, project_id, page=page_no, size=100)
        for row in page.get("content") or []:
            if row.get("securityFindingId"):
                linked, found_page = row, page
                break
        if linked or len(page.get("content") or []) < 100:
            break
    if not linked:
        pytest.skip("当前项目没有由安全扫描发现生成的问题单：请先执行依赖安全扫描并生成问题单后再跑本场景")
    ctx["security_issue"] = linked
    ctx["list_page"] = found_page


@when("我查看该问题单在列表与详情中的安全发现信息")
def _when_load_security_info(client, project_id, ctx):
    issue = ctx["security_issue"]
    resp = client.get(f"/issues/{issue['id']}")
    assert resp.status_code == 200, f"读取问题单详情失败：{resp.status_code} {resp.text[:300]}"
    ctx["detail"] = resp.json()
    page = _list_issues(client, project_id, q=issue.get("issueNo"))
    ctx["scoped_item"] = next((row for row in page.get("content") or [] if row.get("id") == issue["id"]), None)


@then("问题单应展示关联的安全发现 id 与 CVE 编号")
def _then_security_fields_present(ctx):
    for label, row in (("详情", ctx["detail"]), ("列表", ctx["scoped_item"] or {})):
        assert row, f"{label}中找不到该问题单"
        assert row.get("securityFindingId"), f"{label}未展示关联的安全发现 id：{row}"
        assert str(row.get("cveId") or "").strip(), f"{label}未展示 CVE 编号（cveId）：{row}"


@then("列表与详情中的安全发现信息应保持一致")
def _then_security_fields_consistent(ctx):
    item = ctx["scoped_item"]
    detail = ctx["detail"]
    assert item, "在列表里找不到该问题单"
    for key in ("securityFindingId", "cveId", "vulnerabilityId"):
        assert item.get(key) == detail.get(key), (
            f"{key} 在列表与详情不一致：列表={item.get(key)!r} 详情={detail.get(key)!r}"
        )


@then("未关联安全发现的问题单不应展示 CVE 信息")
def _then_unlinked_issue_has_no_cve(ctx):
    for row in ctx["list_page"].get("content") or []:
        if not row.get("securityFindingId"):
            assert not row.get("cveId"), f"未关联安全发现的记录不应出现 cveId：{row}"


# ==================== 场景 7：非成员按编号访问 ====================

@given("我在项目中新建了一个用于越权校验的问题单")
def _given_issue_for_access_control(client, project_id, user_id, ctx):
    ctx["issue"] = _create_issue(client, project_id, user_id, title=f"[BDD]越权-{_unique('越权')}")


@given("我注册了一个不属于该项目的用户")
def _given_non_member_user(base_api, ctx):
    suffix = uuid.uuid4().hex[:10]
    username = f"qa_bdd_nonmember_{suffix}"
    password = f"Nonmember{suffix}9!"
    anon = _new_client(base_api)
    resp = anon.post("/auth/register",
                     data=pb.encode_message({1: username, 2: f"{username}@example.com", 3: password}),
                     headers=PROTO_HEADERS)
    assert resp.status_code in (200, 201), f"注册非成员用户失败：{resp.status_code} {resp.text[:200]}"
    assert pb.parse_message_response(resp.content) == "注册成功", "注册非成员用户未返回成功提示"
    token, uid = _login(anon, username, password)
    ctx["nonmember"] = {"client": _new_client(base_api, token), "user_id": uid, "username": username}


@when("该非成员用户按问题单编号访问该问题单")
def _when_non_member_get_by_no(ctx):
    issue = ctx["issue"]
    resp = ctx["nonmember"]["client"].get(f"/issues/by-no/{issue['issueNo']}")
    ctx["last_status"] = resp.status_code


@then(parsers.parse("接口返回状态码 {code:d}"))
def _then_status_code(ctx, code):
    actual = ctx.get("last_status")
    assert actual == code, f"期望状态码 {code}，实际 {actual}"