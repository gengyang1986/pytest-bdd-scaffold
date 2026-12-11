"""AI 写入待审核（/api/ai-review）BDD 步骤。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/AiWriteReviewController.java
  src/main/java/com/lambdatest/app/aireview/AiWriteReviewService.java
  src/main/java/com/lambdatest/app/aireview/AiTestArtifactService.java

约定：
- baseUrl 与审核人凭据全部来自「环境管理」，代码里不写死地址 / 账号 / Token。
  BASE_URL（或 API_BASE_URL）+ AI_REVIEW_TOKEN，或 AI_REVIEW_USERNAME / AI_REVIEW_PASSWORD（走 /auth/login）。
  可选的仓库认证修正：REPO_AUTH_TYPE / REPO_AUTH_TOKEN / REPO_AUTH_USERNAME。
- 审核类场景会真实处理环境中的待审核数据（通过 / 驳回 / 删除），请在测试环境执行；
  环境里没有对应待审核数据时按 skip 处理，不伪造数据。
"""
from __future__ import annotations

import uuid

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support.env import get
from utils import protobuf_min as pb

scenarios("../features/ai_write_review.feature")

API = "/api"
PROTOBUF = "application/x-protobuf"
KINDS = ("requirement", "issue", "testcase", "testdesign", "feature", "change")
EDITABLE_KINDS = ("requirement", "issue", "testcase", "testdesign")
PENDING_STATUSES = {"pending_review", "pending"}


# ==================== 环境与客户端 ====================

def _api_root() -> str:
    raw = get("API_BASE_URL") or get("BASE_URL") or get("UI_BASE_URL")
    if not raw:
        pytest.skip("缺少 API_BASE_URL / BASE_URL：请在「环境管理」中配置被测服务地址")
    root = raw.rstrip("/")
    if root.endswith("/api"):
        root = root[: -len("/api")]
    return root


def _resolve_token(base_url: str) -> str:
    """优先用环境里配置的令牌；否则用环境里的账号走 protobuf 登录换取 satoken。"""
    token = get("AI_REVIEW_TOKEN") or get("SATOKEN") or get("API_TOKEN")
    if token:
        return token
    username = get("AI_REVIEW_USERNAME") or get("API_USERNAME")
    password = get("AI_REVIEW_PASSWORD") or get("API_PASSWORD")
    if not username or not password:
        pytest.skip(
            "缺少审核人凭据：请在环境管理中配置 AI_REVIEW_TOKEN，"
            "或 AI_REVIEW_USERNAME / AI_REVIEW_PASSWORD"
        )
    client = ApiClient(base_url=base_url)
    payload = pb.encode_message({1: username, 2: password})  # LoginRequest{1:username, 2:password}
    resp = client.post(f"{API}/auth/login", data=payload,
                       headers={"Content-Type": PROTOBUF, "Accept": PROTOBUF})
    if resp.status_code != 200 or not resp.content:
        pytest.skip(f"审核人登录失败（status={resp.status_code}）：请检查环境管理中的账号配置")
    access_token = pb.parse_auth_response(resp.content)["tokens"]["access_token"]
    if not access_token:
        pytest.skip("登录响应中没有 access token，无法调用审核接口")
    return access_token


class AiReviewApi:
    """AI 待审核相关接口的最小客户端（只做 HTTP，不做断言）。"""

    def __init__(self, base_url: str, token: str):
        self.client = ApiClient(base_url=base_url)
        self.client.session.headers.update({"satoken": token, "Accept": "application/json"})

    def list_items(self, kind=None, status=None):
        params = {key: value for key, value in (("kind", kind), ("status", status)) if value}
        return self.client.get(f"{API}/ai-review", params=params)

    def count(self):
        return self.client.get(f"{API}/ai-review/count")

    def approve(self, kind, item_id):
        return self.client.post(f"{API}/ai-review/{kind}/{item_id}/approve")

    def reject(self, kind, item_id, note):
        return self.client.post(f"{API}/ai-review/{kind}/{item_id}/reject", json={"note": note})

    def update_pending(self, kind, item_id, body):
        return self.client.put(f"{API}/ai-review/{kind}/{item_id}", json=body)

    def reassign(self, kind, item_id, owner_id):
        return self.client.post(f"{API}/ai-review/{kind}/{item_id}/owner", json={"ownerId": owner_id})

    def delete(self, kind, item_id):
        return self.client.delete(f"{API}/ai-review/{kind}/{item_id}")

    def set_feature_version(self, item_id, version):
        return self.client.post(f"{API}/ai-review/feature/{item_id}/version", json={"version": version})

    def rename_feature(self, item_id, title):
        return self.client.post(f"{API}/ai-review/feature/{item_id}/title", json={"title": title})

    def retry_feature(self, item_id):
        return self.client.post(f"{API}/ai-review/feature/{item_id}/retry")

    def project_members(self, project_id):
        return self.client.get(f"{API}/test-projects/{project_id}/members")

    def project_versions(self, project_id):
        return self.client.get(f"{API}/projects/{project_id}/versions")

    def project_repos(self, project_id):
        return self.client.get(f"{API}/projects/{project_id}/repos")

    def update_project_repo(self, project_id, repo_id, body):
        return self.client.put(f"{API}/projects/{project_id}/repos/{repo_id}", json=body)

    def test_code(self, project_id):
        return self.client.get(f"{API}/projects/{project_id}/bdd-tests/test-code")


# ==================== 通用小工具 ====================

def _json(resp, default=None):
    try:
        return resp.json()
    except ValueError:
        return default


def _items(resp) -> list:
    data = _json(resp, [])
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("items") or []
    return []


def _status_of(item: dict):
    return item.get("reviewStatus") or item.get("status")


def _is_pending(item: dict) -> bool:
    return _status_of(item) in PENDING_STATUSES


def _find(items, kind, item_id):
    for item in items:
        if item.get("kind") == kind and item.get("id") == item_id:
            return item
    return None


def _reviewable(items, kinds=None) -> list:
    rows = [i for i in items if _is_pending(i) and (kinds is None or i.get("kind") in kinds)]
    return [r for r in rows if r.get("canReview") is True]


def _pending_list(api: AiReviewApi) -> list:
    resp = api.list_items()
    assert resp.status_code == 200, f"查询待审核列表失败：status={resp.status_code} body={resp.text[:400]}"
    return _items(resp)


def _failed_feature_items(api: AiReviewApi) -> list:
    resp = api.list_items(kind="feature", status="failed")
    assert resp.status_code == 200, f"查询推送失败列表失败：status={resp.status_code} body={resp.text[:400]}"
    return _items(resp)


def _count(api: AiReviewApi) -> int:
    resp = api.count()
    assert resp.status_code == 200, f"查询「待我处理」数量失败：status={resp.status_code} body={resp.text[:400]}"
    data = _json(resp, {}) or {}
    return int(data.get("pending") or 0)


@pytest.fixture(scope="session")
def api():
    base_url = _api_root()
    return AiReviewApi(base_url, _resolve_token(base_url))


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


# ==================== Given ====================

@given("环境中存在一条我有权限审核的待审核 AI 产出")
def _given_reviewable_pending(api, ctx):
    items = _pending_list(api)
    candidates = _reviewable(items)
    if not candidates:
        pytest.skip("环境里没有「我可审核的待审核 AI 产出」：请先用 AI 写入工具生成一条待审核记录")
    ctx["target"] = candidates[0]
    ctx["count_before"] = _count(api)


@given("环境中存在一条我有权限审核的可编辑待审核内容")
def _given_editable_pending(api, ctx):
    items = _pending_list(api)
    candidates = _reviewable(items, kinds=EDITABLE_KINDS)
    if not candidates:
        pytest.skip("环境里没有可编辑的待审核内容（requirement / issue / testcase / testdesign）")
    ctx["target"] = candidates[0]


@given("环境中存在一条我有权限管理的待审核 BDD feature 产物")
def _given_pending_feature(api, ctx):
    resp = api.list_items(kind="feature")
    assert resp.status_code == 200, f"查询待审核 feature 失败：status={resp.status_code} body={resp.text[:400]}"
    candidates = _reviewable(_items(resp), kinds=("feature",))
    if not candidates:
        pytest.skip("环境里没有「我可审核的待审核 BDD feature 产物」：请先生成一次 AI 测试代码")
    ctx["target"] = candidates[0]


@given("环境中存在一条我有权限处理且推送失败的 BDD feature 产物")
def _given_failed_feature(api, ctx):
    candidates = [i for i in _failed_feature_items(api) if i.get("canReview") is True]
    if not candidates:
        pytest.skip("环境里没有推送失败的 BDD feature 产物：可先制造一次推送失败（如错误的仓库认证）再执行")
    ctx["target"] = candidates[0]


# ==================== When ====================

@when("我查询默认的待我审核 AI 产出列表")
def _when_list_pending(api, ctx):
    resp = api.list_items()
    ctx["list_resp"] = resp
    ctx["items"] = _items(resp)


@when("我通过审核这条待审核产出")
def _when_approve(api, ctx):
    target = ctx["target"]
    ctx["review_resp"] = api.approve(target["kind"], target["id"])


@when(parsers.parse('我填写驳回原因 "{note}" 并驳回该产出'))
def _when_reject(api, ctx, note):
    target = ctx["target"]
    ctx["reject_note"] = note
    ctx["review_resp"] = api.reject(target["kind"], target["id"], note)


@when("我把它的标题改为带随机后缀的新标题")
def _when_edit_title(api, ctx):
    target = ctx["target"]
    new_title = f"{target.get('title') or '待审核内容'} QA-{uuid.uuid4().hex[:8]}"
    ctx["new_title"] = new_title
    ctx["edit_resp"] = api.update_pending(target["kind"], target["id"], {"title": new_title})


@when("我把它的责任人改派给同项目的另一名成员")
def _when_reassign_owner(api, ctx):
    target = ctx["target"]
    resp = api.project_members(target["projectId"])
    assert resp.status_code == 200, f"查询项目成员失败：status={resp.status_code} body={resp.text[:400]}"
    candidates = [m for m in _items(resp)
                  if m.get("userId") is not None and m.get("userId") != target.get("ownerId")]
    if not candidates:
        pytest.skip("该项目没有其它成员可改派：请先给项目添加一名成员")
    new_owner_id = candidates[0]["userId"]
    ctx["new_owner_id"] = new_owner_id
    ctx["reassign_resp"] = api.reassign(target["kind"], target["id"], new_owner_id)


@when("我把该 feature 产物的版本改为其项目内已有的一个版本")
def _when_set_feature_version(api, ctx):
    target = ctx["target"]
    resp = api.project_versions(target["projectId"])
    assert resp.status_code == 200, f"查询项目版本失败：status={resp.status_code} body={resp.text[:400]}"
    names = [v.get("name") for v in _items(resp) if v.get("name")]
    if not names:
        pytest.skip("该项目没有配置版本（project_versions），无法验证「改版本」")
    version = next((n for n in names if n != target.get("version")), names[0])
    ctx["new_version"] = version
    ctx["version_resp"] = api.set_feature_version(target["id"], version)


@when("我把该 feature 产物重命名为带随机后缀的标题")
def _when_rename_feature(api, ctx):
    target = ctx["target"]
    title = f"{target.get('title') or 'AI feature'} QA-{uuid.uuid4().hex[:8]}"
    ctx["renamed_title"] = title
    ctx["rename_resp"] = api.rename_feature(target["id"], title)


@when("我确认该 feature 产物所属测试仓的认证配置")
def _when_fix_repo_auth(api, ctx):
    target = ctx["target"]
    project_id, repo_id = target.get("projectId"), target.get("repoId")
    if project_id is None or repo_id is None:
        pytest.skip("该 feature 产物未关联测试仓，无法验证「改认证后重试」闭环")
    resp = api.project_repos(project_id)
    assert resp.status_code == 200, f"查询项目代码仓失败：status={resp.status_code} body={resp.text[:400]}"
    repos = [r for r in _items(resp) if r.get("id") == repo_id]
    if not repos:
        pytest.skip(f"测试仓（id={repo_id}）不在项目 {project_id} 的代码仓列表中")
    ctx["repo"] = repos[0]
    auth_type = get("REPO_AUTH_TYPE")
    token = get("REPO_AUTH_TOKEN")
    if not auth_type or not token:
        # 环境未提供新凭据：沿用当前认证配置，仍验证「重试推送」链路
        return
    body = {"authType": auth_type, "token": token}
    username = get("REPO_AUTH_USERNAME")
    if username:
        body["username"] = username
    resp = api.update_project_repo(project_id, repo_id, body)
    assert resp.status_code == 200, f"修正测试仓认证失败：status={resp.status_code} body={resp.text[:400]}"


@when("我重试推送该 feature 产物")
def _when_retry_push(api, ctx):
    ctx["retry_resp"] = api.retry_feature(ctx["target"]["id"])


@when("我删除这条待审核 AI 产出")
def _when_delete(api, ctx):
    target = ctx["target"]
    ctx["delete_resp"] = api.delete(target["kind"], target["id"])


# ==================== Then ====================

@then("接口应返回状态码 200")
def _then_list_ok(ctx):
    resp = ctx["list_resp"]
    assert resp.status_code == 200, f"期望 200，实际 {resp.status_code}：{resp.text[:400]}"


@then("列表中每条产出的状态都应为待审核")
def _then_all_pending(ctx):
    bad = [i for i in ctx["items"] if not _is_pending(i)]
    assert not bad, f"默认列表里出现了非待审核项：{bad[:3]}"


@then("按每种类型分别过滤时应只返回该类型，且各类型条数之和等于总数")
def _then_kind_filter(api, ctx):
    total = len(ctx["items"])
    seen = 0
    for kind in KINDS:
        resp = api.list_items(kind=kind)
        assert resp.status_code == 200, f"按 kind={kind} 过滤失败：status={resp.status_code} body={resp.text[:400]}"
        rows = _items(resp)
        wrong = [r for r in rows if r.get("kind") != kind]
        assert not wrong, f"按 kind={kind} 过滤返回了其它类型：{wrong[:3]}"
        seen += len(rows)
    assert seen == total, f"各类型条数之和 {seen} 与默认列表总数 {total} 不一致"


@then("「待我处理」数量应等于列表中我可审核的待审核产出条数")
def _then_count_matches_list(api, ctx):
    reviewable = [i for i in ctx["items"] if i.get("canReview") is True]
    actual = _count(api)
    assert actual == len(reviewable), (
        f"「待我处理」数量 {actual} 与列表中可审核的待审核条数 {len(reviewable)} 不一致"
    )


@then("审核接口应返回状态码 200")
def _then_approve_ok(ctx):
    resp = ctx["review_resp"]
    assert resp.status_code == 200, f"审核通过失败：status={resp.status_code} body={resp.text[:400]}"


@then("审核结果状态不应再是待审核")
def _then_approved_status(ctx):
    body = _json(ctx["review_resp"], {}) or {}
    status = body.get("status")
    assert status and status not in PENDING_STATUSES, f"审核通过后状态仍为待审核：{status!r}（body={body}）"


@then("该产出应从待我审核列表中消失")
def _then_gone_from_pending(api, ctx):
    target = ctx["target"]
    assert _find(_pending_list(api), target["kind"], target["id"]) is None, (
        f"产出仍在待我审核列表中：{target['kind']}#{target['id']}"
    )


@then("「待我处理」数量应比审核前少一条")
def _then_count_decreased(api, ctx):
    before = ctx["count_before"]
    after = _count(api)
    assert after == before - 1, f"审核后「待我处理」数量未减少一条：before={before} after={after}"


@then('若该产出是 BDD feature，则推送结果应为 "pushed" 或 "failed"，且失败时带可读原因')
def _then_feature_push_result(api, ctx):
    target = ctx["target"]
    if target.get("kind") != "feature":
        return
    body = _json(ctx["review_resp"], {}) or {}
    status = body.get("status")
    assert status in {"pushed", "failed"}, f"BDD feature 审核结果状态异常：{status!r}（body={body}）"
    if status != "failed":
        return
    error = str(body.get("error") or "").strip()
    if not error:
        rows = [i for i in _failed_feature_items(api) if i.get("id") == target["id"]]
        error = str((rows[0].get("errorMsg") if rows else "") or "").strip()
    assert error, "推送失败时应给出可读原因（error / errorMsg 均为空）"


@then('若该 BDD feature 推送成功，则应在「AI 测试代码」列表中状态为 "pushed" 并记录推送分支')
def _then_feature_pushed_visible(api, ctx):
    target = ctx["target"]
    if target.get("kind") != "feature":
        return
    body = _json(ctx["review_resp"], {}) or {}
    if body.get("status") != "pushed":
        return
    assert str(body.get("branch") or "").strip(), f"推送成功后应记录推送分支：{body}"
    resp = api.test_code(target["projectId"])
    assert resp.status_code == 200, f"查询 AI 测试代码列表失败：status={resp.status_code} body={resp.text[:400]}"
    rows = [i for i in _items(resp) if i.get("id") == target["id"]]
    assert rows and rows[0].get("status") == "pushed", (
        f"推送成功后应出现在「AI 测试代码」列表且状态为 pushed：{rows[:1]}"
    )


@then("驳回接口应返回状态码 200")
def _then_reject_ok(ctx):
    resp = ctx["review_resp"]
    assert resp.status_code == 200, f"驳回失败：status={resp.status_code} body={resp.text[:400]}"


@then(parsers.parse('审核结果中的状态应为 "{status}"'))
def _then_review_status(ctx, status):
    body = _json(ctx["review_resp"], {}) or {}
    assert body.get("status") == status, f"期望状态 {status!r}，实际 {body.get('status')!r}（body={body}）"


@then('以 "rejected" 状态查询时应能看到该产出，并带有刚才填写的驳回意见')
def _then_rejected_visible(api, ctx):
    target = ctx["target"]
    resp = api.list_items(kind=target["kind"], status="rejected")
    assert resp.status_code == 200, f"查询已驳回列表失败：status={resp.status_code} body={resp.text[:400]}"
    row = _find(_items(resp), target["kind"], target["id"])
    assert row is not None, f"已驳回产出在 status=rejected 列表中查不到：{target['kind']}#{target['id']}"
    note = row.get("reviewNote")
    assert note == ctx["reject_note"], f"驳回意见未保存：期望 {ctx['reject_note']!r}，实际 {note!r}"


@then("编辑与改派接口都应返回状态码 200")
def _then_edit_and_reassign_ok(ctx):
    for name in ("edit_resp", "reassign_resp"):
        resp = ctx[name]
        assert resp.status_code == 200, f"{name} 失败：status={resp.status_code} body={resp.text[:400]}"


@then("该产出仍应出现在待我审核列表中且状态仍为待审核")
def _then_still_pending(api, ctx):
    target = ctx["target"]
    row = _find(_pending_list(api), target["kind"], target["id"])
    assert row is not None, f"编辑/改派后产出从待我审核列表消失了：{target['kind']}#{target['id']}"
    assert _is_pending(row), f"编辑/改派后状态不再是待审核：{_status_of(row)!r}"


@then("列表中的标题应为修改后的标题，责任人也应为新改派的成员")
def _then_edit_reflected(api, ctx):
    target = ctx["target"]
    row = _find(_pending_list(api), target["kind"], target["id"])
    assert row is not None, f"待我审核列表中找不到该产出：{target['kind']}#{target['id']}"
    assert row.get("title") == ctx["new_title"], (
        f"标题未更新：期望 {ctx['new_title']!r}，实际 {row.get('title')!r}"
    )
    assert row.get("ownerId") == ctx["new_owner_id"], (
        f"责任人未更新：期望 {ctx['new_owner_id']}，实际 {row.get('ownerId')}"
    )


@then("改版本与重命名接口都应返回状态码 200")
def _then_version_rename_ok(ctx):
    for name in ("version_resp", "rename_resp"):
        resp = ctx[name]
        assert resp.status_code == 200, f"{name} 失败：status={resp.status_code} body={resp.text[:400]}"


@then(parsers.parse('该 feature 产物的状态仍应为 "{status}"'))
def _then_feature_status_unchanged(ctx, status):
    for name in ("version_resp", "rename_resp"):
        body = _json(ctx[name], {}) or {}
        assert body.get("status") == status, (
            f"{name} 后审核状态被改变：期望 {status!r}，实际 {body.get('status')!r}（body={body}）"
        )


@then("待我审核列表中该产物的标题与版本应已更新")
def _then_feature_updated_in_list(api, ctx):
    target = ctx["target"]
    row = _find(_pending_list(api), "feature", target["id"])
    assert row is not None, f"改版本/重命名后 feature 从待审核列表消失：feature#{target['id']}"
    assert row.get("title") == ctx["renamed_title"], (
        f"标题未更新：期望 {ctx['renamed_title']!r}，实际 {row.get('title')!r}"
    )
    assert row.get("version") == ctx["new_version"], (
        f"版本未更新：期望 {ctx['new_version']!r}，实际 {row.get('version')!r}"
    )


@then("该产物不应出现在推送失败列表中")
def _then_not_in_failed_list(api, ctx):
    target = ctx["target"]
    assert _find(_failed_feature_items(api), "feature", target["id"]) is None, (
        "改版本 / 重命名不应触发推送，但该产物出现在推送失败列表"
    )


@then("重试接口应返回状态码 200")
def _then_retry_ok(ctx):
    resp = ctx["retry_resp"]
    assert resp.status_code == 200, f"重试推送失败：status={resp.status_code} body={resp.text[:400]}"


@then('重试结果状态应为 "pushed" 或 "failed"')
def _then_retry_status(ctx):
    body = _json(ctx["retry_resp"], {}) or {}
    assert body.get("status") in {"pushed", "failed"}, (
        f"重试结果状态异常：{body.get('status')!r}（body={body}）"
    )


@then("若重试仍失败则应保留可读的失败原因")
def _then_retry_error(api, ctx):
    body = _json(ctx["retry_resp"], {}) or {}
    if body.get("status") != "failed":
        return
    error = str(body.get("error") or "").strip()
    if not error:
        rows = [i for i in _failed_feature_items(api) if i.get("id") == ctx["target"]["id"]]
        error = str((rows[0].get("errorMsg") if rows else "") or "").strip()
    assert error, "重试仍失败时应保留可读的失败原因（error / errorMsg 均为空）"


@then("若重试成功则该产物不应再出现在推送失败列表中")
def _then_retry_success_gone(api, ctx):
    body = _json(ctx["retry_resp"], {}) or {}
    if body.get("status") != "pushed":
        return
    assert _find(_failed_feature_items(api), "feature", ctx["target"]["id"]) is None, (
        "重试推送成功后该产物仍出现在推送失败列表中"
    )


@then('删除接口应返回状态码 200，且结果为 "deleted"')
def _then_delete_ok(ctx):
    resp = ctx["delete_resp"]
    assert resp.status_code == 200, f"删除失败：status={resp.status_code} body={resp.text[:400]}"
    body = _json(resp, {}) or {}
    assert body.get("status") == "deleted", f"删除结果状态异常：{body.get('status')!r}（body={body}）"


@then("「待我处理」数量应比删除前少一条")
def _then_count_decreased_after_delete(api, ctx):
    before = ctx["count_before"]
    after = _count(api)
    assert after == before - 1, f"删除后「待我处理」数量未减少一条：before={before} after={after}"


@then("再次删除该产出应返回 404")
def _then_delete_again_404(api, ctx):
    target = ctx["target"]
    resp = api.delete(target["kind"], target["id"])
    assert resp.status_code == 404, (
        f"重复删除期望 404（记录已不可见），实际 {resp.status_code}：{resp.text[:400]}"
    )