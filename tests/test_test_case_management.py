"""测试用例管理 BDD 步骤（pytest-bdd + requests，全部走 JSON 接口）。

契约来源（源仓 backend_web，main）：
  src/main/java/com/lambdatest/app/controller/TestCaseController.java
  src/main/java/com/lambdatest/app/service/TestCaseService.java
  src/main/java/com/lambdatest/app/service/TestCaseDeletionService.java
  src/main/java/com/lambdatest/app/controller/AiWriteReviewController.java
  src/main/java/com/lambdatest/app/controller/MetadataController.java

环境变量（由「环境管理」提供，禁止在代码里硬编码）：
  API_BASE_URL            后端根地址（未配置时回落到 UI_BASE_URL / BASE_URL + /api）
  API_TOKEN 或 SATOKEN    登录态令牌（Sa-Token，请求头 satoken）
  PROJECT_ID              被测项目 id
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env as env_support
from utils.env import EnvironmentNotConfigured, api_base_url

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "test_case_management.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

CASE_CODE_PATTERN = re.compile(r"^TC-\d{8}-\d{5}$")
HIDDEN_REVIEW_STATUS = ("pending_review", "rejected")


# ==================== fixtures ====================

@pytest.fixture(scope="session")
def api():
    try:
        base = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    token = env_support.get("API_TOKEN") or env_support.get("SATOKEN")
    if not token:
        pytest.skip("缺少环境变量 API_TOKEN（或 SATOKEN）：请在环境管理里配置登录态令牌")
    client = ApiClient(base_url=base)
    client.session.headers.update({"satoken": token, "Accept": "application/json"})
    return client


@pytest.fixture(scope="session")
def project_id():
    raw = env_support.get("PROJECT_ID")
    if not raw:
        pytest.skip("缺少环境变量 PROJECT_ID：请在环境管理里配置被测项目 id")
    try:
        return int(raw)
    except ValueError:
        pytest.skip(f"环境变量 PROJECT_ID 不是整数：{raw!r}")


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {"cleanup": []}


# ==================== helpers ====================

def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _track(ctx, case):
    ctx.setdefault("cleanup", []).append(case)
    return case


def _create_case(api, project_id, title=None, **fields):
    body = {"projectId": project_id, "title": title or _unique("QA-用例")}
    body.update({k: v for k, v in fields.items() if v is not None})
    resp = api.post("test-cases", json=body)
    assert resp.status_code == 201, f"新建用例失败：{resp.status_code} {resp.text[:500]}"
    return resp.json()


def _save_steps(api, case_id, steps):
    resp = api.put(f"test-cases/{case_id}", json={"steps": steps})
    assert resp.status_code == 200, f"保存步骤失败：{resp.status_code} {resp.text[:500]}"
    return resp.json()


def _detail(api, case_id):
    return api.get(f"test-cases/{case_id}")


def _detail_body(api, case_id):
    resp = _detail(api, case_id)
    assert resp.status_code == 200, f"用例详情期望 200，实际 {resp.status_code}：{resp.text[:500]}"
    return resp.json()


def _list_cases(api, project_id, **params):
    query = {"projectId": project_id}
    query.update({k: v for k, v in params.items() if v is not None})
    resp = api.get("test-cases", params=query)
    assert resp.status_code == 200, f"用例列表查询失败：{resp.status_code} {resp.text[:500]}"
    data = resp.json()
    assert isinstance(data, list), f"用例列表应为数组，实际：{str(data)[:300]}"
    return data


def _ids(cases):
    return [c.get("id") for c in cases]


def _metadata_values(api, category):
    resp = api.get("metadata", params={"category": category})
    if resp.status_code != 200:
        return []
    try:
        items = resp.json()
    except ValueError:
        return []
    return [i.get("itemName") for i in items if isinstance(i, dict) and i.get("itemName")]


def _pick_execution_statuses(api, count=2):
    """执行结果必须落在 metadata execution_status 字典里；字典为空时用历史兼容值。"""
    values = _metadata_values(api, "execution_status")
    if not values:
        return ["PASSED", "FAILED"][:count]
    picks = []
    for prefix in ("PASS", "FAIL"):
        for value in values:
            if str(value).upper().startswith(prefix) and value not in picks:
                picks.append(value)
                break
    for value in values:
        if len(picks) >= count:
            break
        if value not in picks:
            picks.append(value)
    while len(picks) < count:
        picks.append(picks[0])
    return picks[:count]


def _create_execution(api, case_id, status):
    resp = api.post(f"test-cases/{case_id}/executions",
                    json={"status": status, "actualResult": f"BDD 自动记录（{status}）"})
    assert resp.status_code == 201, f"记录执行结果失败：{resp.status_code} {resp.text[:500]}"
    body = resp.json()
    assert body.get("executorId"), "执行记录未关联执行人：请确认请求携带了有效登录态令牌"
    return body


def _parse_ts(value):
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


# ==================== Given ====================

@given("我在当前项目准备三条版本与优先级互不相同的测试用例")
def _given_three_cases(api, project_id, ctx):
    ctx["version_a"] = _unique("VER-A")
    ctx["version_b"] = _unique("VER-B")
    ctx["case_main"] = _track(ctx, _create_case(
        api, project_id, title=_unique("QA-主用例"),
        version=ctx["version_a"], priority="P0"))
    ctx["case_other_version"] = _track(ctx, _create_case(
        api, project_id, title=_unique("QA-异版本用例"),
        version=ctx["version_b"], priority="P0"))
    ctx["case_other_priority"] = _track(ctx, _create_case(
        api, project_id, title=_unique("QA-异优先级用例"),
        version=ctx["version_a"], priority="P2"))


@given("我为其中一条用例标记了字典中的标签")
def _given_tagged_case(api, ctx):
    dictionary = _metadata_values(api, "case_tag")
    if not dictionary:
        # 字典未配置时没有可用标签；留空由「按标签筛选」步骤用未知标签验证严格 AND 语义
        ctx["tag"] = None
        return
    tag = dictionary[0]
    resp = api.put(f"test-cases/{ctx['case_main']['id']}/tags", json={"tags": [tag]})
    assert resp.status_code == 200, f"标记用例标签失败：{resp.status_code} {resp.text[:500]}"
    applied = resp.json().get("tags") or []
    ctx["tag"] = tag if tag in applied else None


@given("我为该用例记录了一次执行结果")
def _given_one_execution(api, ctx):
    status = _pick_execution_statuses(api, count=1)[0]
    execution = _create_execution(api, ctx["case_main"]["id"], status)
    ctx["executor_id"] = execution["executorId"]


@given("我在当前项目新建了一条带两条测试步骤的手工测试用例")
def _given_case_with_two_steps(api, project_id, ctx):
    case = _create_case(api, project_id, title=_unique("QA-编辑删除用例"), priority="P2")
    _save_steps(api, case["id"], [
        {"action": "打开用例列表", "expectedResult": "列表加载完成"},
        {"action": "点击新建用例", "expectedResult": "弹出新建表单"},
    ])
    ctx["case"] = _track(ctx, case)


@given("我在当前项目新建了一条带两条测试步骤的测试用例")
def _given_detail_case(api, project_id, ctx):
    case = _create_case(api, project_id, title=_unique("QA-详情用例"), priority="P1")
    _save_steps(api, case["id"], [
        {"action": "打开页面", "expectedResult": "页面加载完成"},
        {"action": "点击提交", "expectedResult": "提示提交成功"},
    ])
    ctx["case"] = _track(ctx, case)


@given("我为该用例记录了一次通过结果与一次失败结果")
def _given_two_executions(api, ctx):
    passed, failed = _pick_execution_statuses(api, count=2)
    first = _create_execution(api, ctx["case"]["id"], passed)
    second = _create_execution(api, ctx["case"]["id"], failed)
    ctx["executions"] = [first, second]


@given("我在当前项目新建了一条正式测试用例")
def _given_formal_case(api, project_id, ctx):
    ctx["control_case"] = _track(ctx, _create_case(
        api, project_id, title=_unique("QA-正式用例"),
        version=_unique("VER-CTRL"), priority="P1"))


# ==================== When（新建 / 保存步骤） ====================

@when("我在当前项目新建一条标题唯一且未指定编号的测试用例")
def _when_create_case(api, project_id, ctx):
    title = _unique("QA-新建用例")
    resp = api.post("test-cases", json={"projectId": project_id, "title": title})
    ctx["create_response"] = resp
    if resp.status_code == 201:
        ctx["new_case"] = resp.json()
        _track(ctx, ctx["new_case"])


@when("我为新建用例保存三条按顺序排列的测试步骤")
def _when_save_steps(api, ctx):
    steps = [
        {"action": "步骤一：登录系统", "expectedResult": "进入首页"},
        {"action": "步骤二：打开测试用例模块", "expectedResult": "展示用例列表"},
        {"action": "步骤三：按优先级筛选", "expectedResult": "只返回 P0 用例"},
    ]
    ctx["submitted_steps"] = steps
    _save_steps(api, ctx["new_case"]["id"], steps)


# ==================== When（筛选） ====================

@when("我按版本与优先级同时筛选当前项目的用例列表")
def _when_filter_version_priority(api, project_id, ctx):
    ctx["by_version_priority"] = _ids(_list_cases(
        api, project_id, version=ctx["version_a"], priority="P0"))


@when("我按版本单独筛选当前项目的用例列表")
def _when_filter_version(api, project_id, ctx):
    ctx["by_version"] = _ids(_list_cases(api, project_id, version=ctx["version_a"]))


@when("我按标签筛选当前项目的用例列表")
def _when_filter_tag(api, project_id, ctx):
    tag = ctx.get("tag")
    if tag:
        ctx["tag_is_unknown"] = False
        ctx["by_tag"] = _ids(_list_cases(api, project_id, tag=tag))
    else:
        # 标签字典为空时，用「字典里可能有、但没有用例在用」的未知标签验证严格 AND：结果必须为空
        ctx["tag_is_unknown"] = True
        ctx["by_tag"] = _ids(_list_cases(api, project_id, tag=_unique("qa-no-such-tag")))


@when("我按执行状态 NONE 筛选当前项目的用例列表")
def _when_filter_exec_status_none(api, project_id, ctx):
    ctx["by_exec_none"] = _ids(_list_cases(api, project_id, execStatus="NONE"))


@when("我按执行人筛选当前项目的用例列表")
def _when_filter_executor(api, project_id, ctx):
    ctx["by_executor"] = _ids(_list_cases(api, project_id, executorId=ctx["executor_id"]))


# ==================== When（编辑 / 删除 / 详情 / 审核队列） ====================

@when("我把该用例的标题、优先级与步骤整体更新")
def _when_update_case(api, ctx):
    case_id = ctx["case"]["id"]
    ctx["updated_title"] = _unique("QA-已编辑用例")
    ctx["updated_steps"] = [
        {"action": "步骤一：打开列表", "expectedResult": "列表展示用例"},
        {"action": "步骤二：按优先级筛选", "expectedResult": "只返回目标用例"},
    ]
    resp = api.put(f"test-cases/{case_id}", json={
        "title": ctx["updated_title"],
        "priority": "P0",
        "steps": ctx["updated_steps"],
    })
    assert resp.status_code == 200, f"编辑用例失败：{resp.status_code} {resp.text[:500]}"


@when("我删除该用例")
def _when_delete_case(api, ctx):
    ctx["delete_response"] = api.delete(f"test-cases/{ctx['case']['id']}")


@when("我查看该用例详情")
def _when_view_detail(api, ctx):
    ctx["detail"] = _detail_body(api, ctx["case"]["id"])


@when("我查看该用例的执行历史")
def _when_view_executions(api, ctx):
    resp = api.get(f"test-cases/{ctx['case']['id']}/executions")
    assert resp.status_code == 200, f"执行历史查询失败：{resp.status_code} {resp.text[:500]}"
    history = resp.json()
    assert isinstance(history, list), f"执行历史应为数组，实际：{str(history)[:300]}"
    ctx["history"] = history


@when("我读取 AI 审核队列中的测试用例")
def _when_read_review_queue(api, ctx):
    resp = api.get("ai-review", params={"kind": "testcase", "status": "all"})
    assert resp.status_code == 200, f"读取 AI 审核队列失败：{resp.status_code} {resp.text[:500]}"
    items = resp.json().get("items") or []
    cases = [i for i in items if isinstance(i, dict) and (i.get("kind") or "testcase") == "testcase"]
    ctx["review_case_ids"] = [i.get("id") for i in cases]
    ctx["hidden_case_ids"] = [i.get("id") for i in cases
                              if i.get("reviewStatus") in HIDDEN_REVIEW_STATUS]


# ==================== Then（新建） ====================

@then(parsers.parse("新建响应的状态码为 {expected:d}"))
def _then_create_status(ctx, expected):
    response = ctx.get("create_response")
    assert response is not None, "尚未发起新建请求"
    assert response.status_code == expected, (
        f"期望状态码 {expected}，实际 {response.status_code}；响应：{response.text[:500]}"
    )


@then("新建用例的编号符合 TC-YYYYMMDD-NNNNN 格式")
def _then_case_code(ctx):
    code = (ctx.get("new_case") or {}).get("code")
    assert code, f"新建用例未返回编号：{ctx.get('new_case')}"
    assert CASE_CODE_PATTERN.match(code), f"用例编号格式不符合 TC-YYYYMMDD-NNNNN：{code}"


@then("新建用例的优先级与状态为服务端默认值")
def _then_defaults(ctx):
    case = ctx.get("new_case") or {}
    assert case.get("priority") == "P1", f"priority 缺省应为 P1，实际 {case.get('priority')!r}"
    assert case.get("status") == "draft", f"status 缺省应为 draft，实际 {case.get('status')!r}"
    assert case.get("caseType") == "functional", f"caseType 缺省应为 functional，实际 {case.get('caseType')!r}"


@then("用例详情中的步骤应按序号升序返回且内容与我提交的一致")
def _then_steps_saved(api, ctx):
    steps = _detail_body(api, ctx["new_case"]["id"]).get("steps") or []
    submitted = ctx["submitted_steps"]
    assert [s.get("stepNumber") for s in steps] == list(range(1, len(submitted) + 1)), (
        f"步骤序号应为 1..{len(submitted)}，实际 {[s.get('stepNumber') for s in steps]}"
    )
    assert [s.get("action") for s in steps] == [s["action"] for s in submitted]
    assert [s.get("expectedResult") for s in steps] == [s["expectedResult"] for s in submitted]


@then("用例详情中的步骤类型默认为手工步骤")
def _then_steps_manual(api, ctx):
    steps = _detail_body(api, ctx["new_case"]["id"]).get("steps") or []
    assert steps, "用例详情未返回任何步骤"
    for step in steps:
        assert step.get("stepType") == "manual", f"未指定类型的步骤应为 manual，实际 {step.get('stepType')!r}"


# ==================== Then（筛选） ====================

@then("结果只包含该版本且该优先级的用例")
def _then_filter_version_priority(ctx):
    ids = set(ctx["by_version_priority"])
    assert ctx["case_main"]["id"] in ids, "版本 + 优先级同时筛选应包含目标用例（两者可叠加）"
    for other in (ctx["case_other_version"]["id"], ctx["case_other_priority"]["id"]):
        assert other not in ids, f"版本或优先级不匹配的用例不应返回：{other}"


@then("结果包含该版本下不同优先级的用例")
def _then_filter_version(ctx):
    ids = set(ctx["by_version"])
    for expected in (ctx["case_main"]["id"], ctx["case_other_priority"]["id"]):
        assert expected in ids, f"同版本不同优先级的用例都应返回：{expected}"
    assert ctx["case_other_version"]["id"] not in ids, "其它版本的用例不应返回"


@then("结果只包含命中该标签的用例")
def _then_filter_tag(ctx):
    ids = set(ctx["by_tag"])
    if ctx.get("tag_is_unknown"):
        assert ids == set(), f"未知标签（无任何用例使用）应返回空集（严格 AND），实际 {sorted(ids)[:10]}"
        return
    assert ctx["case_main"]["id"] in ids, f"已标记标签 {ctx['tag']!r} 的用例应返回"
    assert ctx["case_other_priority"]["id"] not in ids, "未标记该标签的用例不应返回"


@then("结果不包含已有执行记录的用例而包含未执行的用例")
def _then_filter_exec_none(ctx):
    ids = set(ctx["by_exec_none"])
    assert ctx["case_main"]["id"] not in ids, "execStatus=NONE 只应返回没有任何执行记录的用例"
    assert ctx["case_other_priority"]["id"] in ids, "从未执行的用例应出现在 execStatus=NONE 的结果里"


@then("结果只包含最近一次执行人为该用户的用例")
def _then_filter_executor(ctx):
    ids = set(ctx["by_executor"])
    assert ctx["case_main"]["id"] in ids, "最近一次执行人是该用户的用例应返回"
    assert ctx["case_other_priority"]["id"] not in ids, "没有执行记录的用例不应按执行人命中"


# ==================== Then（编辑 / 删除） ====================

@then("用例详情返回更新后的标题与优先级")
def _then_updated_fields(api, ctx):
    detail = _detail_body(api, ctx["case"]["id"])
    assert detail.get("title") == ctx["updated_title"], f"标题未更新：{detail.get('title')!r}"
    assert detail.get("priority") == "P0", f"优先级未更新：{detail.get('priority')!r}"
    ctx["detail"] = detail


@then("用例详情中的步骤被整体覆盖为新的两步")
def _then_steps_replaced(ctx):
    steps = ctx["detail"].get("steps") or []
    assert [s.get("stepNumber") for s in steps] == [1, 2], (
        f"步骤应被整体覆盖并重排序号，实际 {[s.get('stepNumber') for s in steps]}"
    )
    assert [s.get("action") for s in steps] == [s["action"] for s in ctx["updated_steps"]]
    assert [s.get("expectedResult") for s in steps] == [s["expectedResult"] for s in ctx["updated_steps"]]


@then(parsers.parse("删除响应的状态码为 {expected:d}"))
def _then_delete_status(ctx, expected):
    response = ctx.get("delete_response")
    assert response is not None, "尚未发起删除请求"
    assert response.status_code == expected, (
        f"期望状态码 {expected}，实际 {response.status_code}；响应：{response.text[:500]}"
    )
    ctx["delete_body"] = response.json() if response.content else {}


@then("删除响应返回了用例数与测试仓代码清理统计")
def _then_delete_stats(ctx):
    body = ctx.get("delete_body") or {}
    assert isinstance(body, dict), f"删除响应应为 JSON 对象，实际：{body!r}"
    assert "deletedCases" in body, f"删除响应缺少 deletedCases：{body}"
    assert body["deletedCases"] >= 1, f"删除用例数应 >= 1，实际 {body['deletedCases']}"
    for key in ("changedFeatures", "deletedFiles"):
        assert key in body, f"删除响应缺少测试仓清理统计字段 {key}：{body}"


@then("该手工用例不产生测试仓代码变更")
def _then_no_repo_change(ctx):
    body = ctx.get("delete_body") or {}
    assert body.get("changedFeatures") == 0, f"手工用例不应改动测试仓 feature 文件：{body}"
    assert body.get("deletedFiles") == 0, f"手工用例不应删除测试仓文件：{body}"


@then("该用例不再出现在项目用例列表中")
def _then_case_gone_from_list(api, project_id, ctx):
    ids = set(_ids(_list_cases(api, project_id)))
    assert ctx["case"]["id"] not in ids, "已删除的用例不应再出现在项目用例列表中"


@then(parsers.parse("再次查看该用例详情返回 {expected:d}"))
def _then_detail_status(api, ctx, expected):
    resp = _detail(api, ctx["case"]["id"])
    assert resp.status_code == expected, (
        f"用例详情期望 {expected}，实际 {resp.status_code}；响应：{resp.text[:300]}"
    )


# ==================== Then（详情 / 执行历史） ====================

@then("详情返回的步骤按序号升序排列")
def _then_detail_steps_ordered(ctx):
    steps = ctx["detail"].get("steps") or []
    assert len(steps) == 2, f"期望 2 条步骤，实际 {len(steps)}"
    numbers = [s.get("stepNumber") for s in steps]
    assert numbers == sorted(numbers) == [1, 2], f"步骤应按序号升序返回，实际 {numbers}"
    assert steps[0].get("action") == "打开页面"


@then("详情包含 AI 测试依据数组（手工用例为空数组）")
def _then_detail_evidence(ctx):
    detail = ctx["detail"]
    assert "evidence" in detail, f"用例详情缺少 evidence（AI 测试依据）字段：{sorted(detail.keys())}"
    evidence = detail["evidence"]
    assert isinstance(evidence, list), f"evidence 应为数组，实际 {type(evidence).__name__}"
    assert evidence == [], f"手工新建用例没有 AI 测试依据，应为空数组，实际 {evidence}"


@then("详情包含 AI 来源关联字段")
def _then_detail_ai_source(ctx):
    detail = ctx["detail"]
    for key in ("aiGenerated", "aiSourceArtifactId", "aiSourceFeaturePath",
                "aiSourceRef", "aiSourceScenarioName", "aiSourceScenarioIndex"):
        assert key in detail, f"用例详情缺少 AI 来源关联字段：{key}"
    assert detail.get("aiGenerated") is False, f"手工用例的 aiGenerated 应为 false，实际 {detail.get('aiGenerated')!r}"


@then("执行历史最新在前且包含刚记录的执行")
def _then_history_newest_first(ctx):
    history = ctx["history"]
    assert len(history) >= 2, f"期望至少 2 条执行记录，实际 {len(history)}"
    latest_expected = ctx["executions"][1]["id"]
    assert history[0].get("id") == latest_expected, (
        f"执行历史应最新在前：期望首条 {latest_expected}，实际 {history[0].get('id')}"
    )
    recorded = {e["id"] for e in ctx["executions"]}
    assert recorded <= {h.get("id") for h in history}, "刚记录的执行未出现在执行历史中"
    times = [_parse_ts(h.get("executedAt")) for h in history if h.get("executedAt")]
    assert times == sorted(times, reverse=True), "执行历史应按 executedAt 倒序"


@then("执行历史条目包含执行状态标签、执行人、执行时间与附件列表")
def _then_history_entry_fields(ctx):
    target = ctx["executions"][1]
    entry = next((h for h in ctx["history"] if h.get("id") == target["id"]), None)
    assert entry is not None, "执行历史中找不到刚记录的执行"
    assert entry.get("status"), f"执行条目缺少 status：{entry}"
    assert entry.get("statusLabel"), f"执行条目缺少 statusLabel（字典展示值）：{entry}"
    assert entry.get("executorId") == target["executorId"], (
        f"executorId 不一致：{entry.get('executorId')} vs {target['executorId']}"
    )
    assert entry.get("executorName"), f"执行条目缺少 executorName：{entry}"
    assert entry.get("executedAt"), f"执行条目缺少 executedAt：{entry}"
    assert isinstance(entry.get("attachments"), list), f"执行条目 attachments 应为数组：{entry}"


# ==================== Then（AI 审核可见性） ====================

@then("审核队列中的待审核与已驳回用例都不出现在正式用例列表")
def _then_hidden_cases_absent(api, project_id, ctx):
    formal_ids = set(_ids(_list_cases(api, project_id)))
    leaked = sorted(formal_ids & set(ctx.get("hidden_case_ids") or []))
    assert not leaked, (
        "reviewStatus 为 pending_review / rejected 的用例不应进入正式用例列表，却出现了：" + str(leaked)
    )


@then("我新建的正式用例出现在正式用例列表中")
def _then_formal_case_present(api, project_id, ctx):
    formal_ids = set(_ids(_list_cases(api, project_id)))
    assert ctx["control_case"]["id"] in formal_ids, "人工新建的正式用例应出现在正式用例列表中"


# ==================== 清理 ====================

@then("本次准备的用例已被清理")
def _then_cleanup(api, ctx):
    for case in ctx.get("cleanup") or []:
        resp = api.delete(f"test-cases/{case['id']}")
        assert resp.status_code in (200, 204, 404), (
            f"清理用例 {case['id']} 失败：{resp.status_code} {resp.text[:300]}"
        )