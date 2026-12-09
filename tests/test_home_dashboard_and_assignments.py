"""首页「度量」与「分配给我」接口 BDD 步骤（pytest-bdd + requests）。

契约来源（源仓 backend_web，main 分支）：
  src/main/java/com/lambdatest/app/controller/HomeMetricsController.java
        GET /api/home/metrics?projectId=&days=
          200 {rangeDays, requirements, issues, executions, testCases, daily}
          days 由服务端夹到 7..90（默认 30）；daily 按天补齐、以今天结尾；
          非项目成员 / 项目不存在 → 404 且响应体为空（不泄露项目存在性）
  src/main/java/com/lambdatest/app/controller/MyAssignmentsController.java
        GET /api/my-assignments?kind=requirement|issue|testcase&projectId=&status=&page=&size=
          200 {kind, content, total, allTotal, statusOptions, page, size}
          分页默认 page=0/size=10，size 上限 100；未知 kind → 422
  src/main/java/com/lambdatest/app/home/HomeMetricsService.java
  src/main/java/com/lambdatest/app/home/MyAssignmentsService.java
  src/main/java/com/lambdatest/app/repo/RepoAccessGuard.java

环境变量（全部来自「环境管理」，代码里不写默认地址/账号/令牌）：
  API_BASE_URL 或 UI_BASE_URL   被测服务地址
  PROJECT_ID                    首页度量所属项目 id
  QA_USERNAME / QA_PASSWORD     该项目成员账号（登录换取 satoken）
非成员场景使用随机注册的新账号，不依赖环境里既有的“非成员”数据。
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
import requests
from pytest_bdd import given, parsers, scenarios, then, when

from support.env import get
from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

# 基于当前文件位置解析 feature 路径，避免工作目录不同导致的 FileNotFoundError
FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "home_dashboard_and_assignments.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
ASSIGNMENT_KINDS = ("requirement", "issue", "testcase")


class HomeApi:
    """首页相关接口的最小客户端：地址与账号只来自环境变量。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    # ---------- 认证（application/x-protobuf） ----------
    def register(self, username: str, email: str, password: str):
        payload = pb.encode_message({1: username, 2: email, 3: password})
        resp = self.session.post(
            self._url("/auth/register"),
            data=payload,
            headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
            timeout=20,
        )
        message = pb.parse_message_response(resp.content) if resp.content else ""
        return resp.status_code, message

    def login(self, username: str, password: str) -> str:
        payload = pb.encode_message({1: username, 2: password})
        resp = self.session.post(
            self._url("/auth/login"),
            data=payload,
            headers={"Content-Type": PROTOBUF_CONTENT_TYPE, "Accept": PROTOBUF_CONTENT_TYPE},
            timeout=20,
        )
        assert resp.status_code == 200, f"登录失败：status={resp.status_code}"
        token = pb.parse_auth_response(resp.content)["tokens"]["access_token"]
        assert token, "登录响应中没有 access_token"
        return token

    # ---------- 首页 ----------
    def metrics(self, token: str, project_id: int, days: int) -> requests.Response:
        return self.session.get(
            self._url("/home/metrics"),
            params={"projectId": project_id, "days": days},
            headers={"satoken": token},
            timeout=30,
        )

    def assignments(self, token: str, kind: str, project_id: int, page: int, size: int) -> requests.Response:
        return self.session.get(
            self._url("/my-assignments"),
            params={"kind": kind, "projectId": project_id, "page": page, "size": size},
            headers={"satoken": token},
            timeout=30,
        )


def _json(resp: requests.Response):
    try:
        return resp.json()
    except ValueError:
        return None


def _snapshot(resp: requests.Response) -> dict:
    return {"status": resp.status_code, "body": _json(resp), "text": resp.text}


def _assert_distribution(rows, label: str) -> None:
    """分布项契约：[{code, count}]。"""
    assert isinstance(rows, list), f"{label} 应为数组，实际 {type(rows)}"
    for row in rows:
        assert set(row.keys()) == {"code", "count"}, f"{label} 分布项字段不符合契约：{row}"
        assert isinstance(row["count"], int) and row["count"] >= 0, f"{label} 分布计数非法：{row}"


@pytest.fixture(scope="session")
def home_api():
    try:
        base_url = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    return HomeApi(base_url)


@pytest.fixture(scope="session")
def project_id():
    raw = get("PROJECT_ID") or get("HOME_PROJECT_ID")
    if not raw:
        pytest.skip("缺少环境变量 PROJECT_ID：请配置首页度量所属的项目 id")
    try:
        return int(raw)
    except ValueError:  # pragma: no cover - 环境配置错误
        pytest.skip(f"环境变量 PROJECT_ID 不是合法整数：{raw!r}")


@pytest.fixture(scope="session")
def member_token(home_api):
    """项目成员令牌：账号来自环境管理，不在代码里写死。"""
    username = get("QA_USERNAME") or get("TEST_USERNAME")
    password = get("QA_PASSWORD") or get("TEST_PASSWORD")
    if not username or not password:
        pytest.skip("缺少环境变量 QA_USERNAME / QA_PASSWORD：需配置为该项目成员账号")
    return home_api.login(username, password)


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


# ==================== Given ====================

@given("我已用项目成员账号登录首页接口")
def _given_member_login(ctx, member_token):
    ctx["token"] = member_token


@given("我用一个不属于该项目的账号登录首页接口")
def _given_non_member_login(ctx, home_api):
    """随机注册的新账号天然不是项目成员，可重复执行且不依赖既有数据。"""
    suffix = uuid.uuid4().hex[:12]
    account = {
        "username": f"qa_home_{suffix}",
        "email": f"qa_home_{suffix}@example.com",
        "password": f"Homeqa{suffix}9!",
    }
    status, message = home_api.register(**account)
    assert status == 201, f"前置注册随机账号失败：status={status} message={message!r}"
    ctx["account"] = account
    ctx["token"] = home_api.login(account["username"], account["password"])


# ==================== When ====================

@when(parsers.parse("我请求首页度量接口，天数范围为 {days:d} 天"))
def _when_metrics(home_api, project_id, ctx, days):
    ctx["response"] = _snapshot(home_api.metrics(ctx["token"], project_id, days))


@when(parsers.parse("我用该账号请求首页度量接口，天数范围为 {days:d} 天"))
def _when_metrics_with_current_account(home_api, project_id, ctx, days):
    ctx["response"] = _snapshot(home_api.metrics(ctx["token"], project_id, days))


@when("我依次按需求、问题单与测试用例请求分配给我的列表，页码 0，每页 10")
def _when_list_assignments(home_api, project_id, ctx):
    token = ctx["token"]
    ctx["assignments"] = {
        kind: _snapshot(home_api.assignments(token, kind, project_id, 0, 10)) for kind in ASSIGNMENT_KINDS
    }


@when("我用每页 5 条请求需求列表的第 0 页与第 1 页")
def _when_list_requirement_pages(home_api, project_id, ctx):
    token = ctx["token"]
    ctx["pages"] = [
        _snapshot(home_api.assignments(token, "requirement", project_id, page, 5)) for page in (0, 1)
    ]


# ==================== Then ====================

@then(parsers.parse("首页接口响应状态码为 {expected:d}"))
def _then_status_code(ctx, expected):
    snap = ctx["response"]
    assert snap["status"] == expected, (
        f"期望状态码 {expected}，实际 {snap['status']}；响应内容：{(snap['text'] or '')[:500]}"
    )


@then(parsers.parse("度量响应的天数范围应为 {range_days:d} 天，每日趋势正好 {trend_days:d} 天且以今天结尾"))
def _then_metrics_range(ctx, range_days, trend_days):
    snap = ctx["response"]
    assert snap["status"] == 200, f"期望 200，实际 {snap['status']}；响应内容：{(snap['text'] or '')[:500]}"
    body = snap["body"]
    assert isinstance(body, dict), f"度量响应不是 JSON 对象：{(snap['text'] or '')[:500]}"
    assert body.get("rangeDays") == range_days, f"rangeDays 回显错误：{body.get('rangeDays')}"

    daily = body.get("daily")
    assert isinstance(daily, list), f"daily 应为数组，实际 {type(daily)}"
    assert len(daily) == trend_days, f"daily 天数应为 {trend_days}，实际 {len(daily)}"

    today = date.today()
    expected_dates = [(today - timedelta(days=trend_days - 1 - i)).isoformat() for i in range(trend_days)]
    assert [row.get("date") for row in daily] == expected_dates, (
        f"daily 日期序列应以今天 {today.isoformat()} 结尾且连续"
    )
    for row in daily:
        for key in ("reqCreated", "reqDone", "issueCreated", "issueResolved"):
            value = row.get(key)
            assert isinstance(value, int) and value >= 0, f"daily.{key} 非法：{row}"


@then("度量响应应包含需求、问题单、执行与测试用例四组指标")
def _then_metrics_blocks(ctx):
    body = ctx["response"]["body"]

    req = body.get("requirements")
    assert isinstance(req, dict), f"requirements 缺失：{body}"
    for key in ("total", "done", "created", "completed"):
        assert isinstance(req.get(key), int) and req[key] >= 0, f"requirements.{key} 非法：{req}"
    assert req["done"] <= req["total"], f"完成数不应超过需求总数：{req}"
    assert req["created"] <= req["total"], f"区间新增不应超过需求总数：{req}"
    assert req["completed"] <= req["done"], f"区间完成不应超过完成总数：{req}"
    avg_cycle = req.get("avgCycleDays")
    assert avg_cycle is None or avg_cycle >= 0, f"requirements.avgCycleDays 非法：{avg_cycle}"
    _assert_distribution(req.get("statusDistribution"), "requirements.statusDistribution")

    issue = body.get("issues")
    assert isinstance(issue, dict), f"issues 缺失：{body}"
    for key in ("total", "open", "created", "resolved"):
        assert isinstance(issue.get(key), int) and issue[key] >= 0, f"issues.{key} 非法：{issue}"
    assert issue["open"] <= issue["total"], f"未关闭数不应超过问题单总数：{issue}"
    assert issue["resolved"] <= issue["total"], f"已解决数不应超过问题单总数：{issue}"
    assert issue["created"] <= issue["total"], f"区间新增不应超过问题单总数：{issue}"
    avg_fix = issue.get("avgFixDays")
    assert avg_fix is None or avg_fix >= 0, f"issues.avgFixDays 非法：{avg_fix}"
    _assert_distribution(issue.get("severityDistribution"), "issues.severityDistribution")

    execution = body.get("executions")
    assert isinstance(execution, dict), f"executions 缺失：{body}"
    for key in ("total", "passed", "failed", "blocked"):
        assert isinstance(execution.get(key), int) and execution[key] >= 0, f"executions.{key} 非法：{execution}"
    assert execution["passed"] + execution["failed"] + execution["blocked"] <= execution["total"], (
        f"通过/失败/阻塞之和不应超过执行总数：{execution}"
    )
    pass_rate = execution.get("passRate")
    if execution["total"] == 0:
        assert pass_rate is None, f"无执行样本时 passRate 应为 null（前端显示「—」）：{execution}"
    else:
        assert isinstance(pass_rate, (int, float)) and 0 <= pass_rate <= 100, f"passRate 非法：{execution}"

    cases = body.get("testCases")
    assert isinstance(cases, dict), f"testCases 缺失：{body}"
    assert isinstance(cases.get("total"), int) and cases["total"] >= 0, f"testCases.total 非法：{cases}"


@then("三类列表的响应状态码均为 200")
def _then_all_assignments_ok(ctx):
    for kind, snap in ctx["assignments"].items():
        assert snap["status"] == 200, (
            f"{kind} 列表期望 200，实际 {snap['status']}；响应内容：{(snap['text'] or '')[:500]}"
        )


@then("每类列表的类型、页码、每页条数与条目字段均符合契约")
def _then_assignments_contract(ctx):
    for kind, snap in ctx["assignments"].items():
        body = snap["body"]
        assert isinstance(body, dict), f"{kind} 列表响应不是 JSON 对象：{(snap['text'] or '')[:500]}"
        assert body.get("kind") == kind, f"{kind} 列表 kind 回显错误：{body.get('kind')}"
        assert body.get("page") == 0, f"{kind} 列表页码回显错误：{body.get('page')}"
        assert body.get("size") == 10, f"{kind} 列表每页条数回显错误：{body.get('size')}"

        content = body.get("content")
        assert isinstance(content, list), f"{kind} 列表 content 应为数组，实际 {type(content)}"
        assert len(content) <= 10, f"{kind} 列表首屏条目数不应超过每页条数：{len(content)}"

        total = body.get("total")
        all_total = body.get("allTotal")
        assert isinstance(total, int) and total >= 0, f"{kind} 列表 total 非法：{total}"
        assert isinstance(all_total, int) and all_total >= 0, f"{kind} 列表 allTotal 非法：{all_total}"
        assert total <= all_total, f"{kind} 列表 total({total}) 不应超过 allTotal({all_total})"
        assert len(content) == min(total, 10), f"{kind} 列表首页条目数与 total 不一致：{total}/{len(content)}"

        options = body.get("statusOptions")
        assert isinstance(options, list), f"{kind} 列表 statusOptions 应为数组，实际 {type(options)}"
        option_values = set()
        for option in options:
            assert set(option.keys()) == {"value", "label"}, f"{kind} 状态选项字段不符合契约：{option}"
            option_values.add(option["value"])

        for item in content:
            assert item.get("kind") == kind, f"{kind} 列表条目类型不一致：{item}"
            assert isinstance(item.get("id"), int), f"{kind} 列表条目缺少 id：{item}"
            assert item.get("title") is not None, f"{kind} 列表条目缺少 title：{item}"
            for key in ("status", "statusLabel", "updatedAt"):
                assert key in item, f"{kind} 列表条目缺少字段 {key}：{item}"
            if item["status"] is not None:
                assert item["status"] in option_values, f"{kind} 条目状态未出现在 statusOptions 中：{item}"


@then("两页结果不应重复，且页码回显与请求一致")
def _then_pages_not_overlapped(ctx):
    first, second = ctx["pages"]
    for expected_page, snap in enumerate(ctx["pages"]):
        assert snap["status"] == 200, (
            f"第 {expected_page} 页期望 200，实际 {snap['status']}；响应内容：{(snap['text'] or '')[:500]}"
        )
        body = snap["body"]
        assert body.get("page") == expected_page, f"页码回显错误：{body.get('page')}"
        assert body.get("size") == 5, f"每页条数回显错误：{body.get('size')}"
        assert len(body.get("content") or []) <= 5, f"第 {expected_page} 页条目数超过每页条数"

    body0, body1 = first["body"], second["body"]
    assert body0.get("total") == body1.get("total"), "同一筛选条件下两页 total 应一致"
    ids0 = [item["id"] for item in body0.get("content") or []]
    ids1 = [item["id"] for item in body1.get("content") or []]
    assert not set(ids0) & set(ids1), f"分页结果出现重复条目：{ids0} vs {ids1}"
    if body0["total"] > 5:
        assert ids0 and ids1, f"总量 {body0['total']} 超过一页时两页都应返回数据"


@then("首页度量的错误响应体应为空")
def _then_not_found_body_empty(ctx):
    snap = ctx["response"]
    assert snap["status"] == 404, f"非项目成员应以 404 语义拒绝，实际 {snap['status']}"
    assert (snap["text"] or "").strip() == "", (
        f"非成员访问不应泄露任何内容，实际响应体：{(snap['text'] or '')[:300]}"
    )