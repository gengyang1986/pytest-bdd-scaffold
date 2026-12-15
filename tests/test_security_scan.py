"""项目级安全扫描 BDD 步骤（pytest-bdd + requests）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/SecurityScanController.java
  src/main/java/com/lambdatest/app/security/SecurityScanService.java
  src/main/java/com/lambdatest/app/security/SecurityFindingService.java
  src/main/java/com/lambdatest/app/security/SecurityIssueService.java

环境变量（在「环境管理」配置，代码里不写默认值）：
  API_BASE_URL、PROJECT_ID
  ADMIN_TOKEN 或 ADMIN_USERNAME + ADMIN_PASSWORD
  MEMBER_TOKEN 或 MEMBER_USERNAME + MEMBER_PASSWORD（仅有项目成员角色，无 admin/manager）
  可选：SECURITY_SCAN_REPO_NAME、SECURITY_SCAN_REF、SECURITY_FINDING_ID
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import requests
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "security_scan.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

JSON_TYPE = "application/json"
PROTOBUF_TYPE = "application/x-protobuf"
RUN_STATUSES = {"running", "success", "failed", "stopped"}
FINDING_STATUSES = {"candidate", "reviewing", "affected", "not_affected", "needs_review", "suppressed", "resolved"}
AI_VERDICT_TO_STATUS = {"affected": "affected", "not_affected": "not_affected", "needs_review": "needs_review"}
REVIEW_REJECT_MESSAGES = ("仅 critical/high/KEV 发现支持 AI 复核", "该发现已有 AI 结论")
AI_PROVIDER_MISSING = "未配置 AI 供应商"
MANAGER_REQUIRED = "需要项目管理员或项目经理权限"


# ---------------------------------------------------------------- 基础工具

def _env(*names):
    for name in names:
        value = os.getenv(name)
        if value and value.strip():
            return value.strip()
    return None


def _login(base_url: str, username: str, password: str):
    """走 protobuf 登录接口换取 access token（与前端登录同一链路）。"""
    resp = requests.post(
        f"{base_url}/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers={"Content-Type": PROTOBUF_TYPE, "Accept": PROTOBUF_TYPE},
        timeout=20,
    )
    if resp.status_code != 200 or not resp.content:
        return None
    token = pb.parse_auth_response(resp.content)["tokens"]["access_token"]
    return token or None


def _resolve_token(base_url: str, role: str):
    token = _env(f"{role}_TOKEN")
    if token:
        return token
    username = _env(f"{role}_USERNAME")
    password = _env(f"{role}_PASSWORD")
    if username and password:
        return _login(base_url, username, password)
    return None


def _json(resp: requests.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class SecurityApi:
    """安全扫描接口封装：路径相对 api_base_url（已含 /api），认证走 satoken 请求头。"""

    def __init__(self, base_url: str):
        self.client = ApiClient(base_url)

    @staticmethod
    def _headers(token: str) -> dict:
        return {"satoken": token, "Accept": JSON_TYPE}

    @staticmethod
    def _path(project_id: int, suffix: str = "") -> str:
        return f"/projects/{project_id}/security{suffix}"

    def scan_options(self, project_id: int, token: str) -> requests.Response:
        return self.client.get(self._path(project_id, "/scan-options"), headers=self._headers(token))

    def start_scan(self, project_id: int, token: str, payload: dict) -> requests.Response:
        return self.client.post(self._path(project_id, "/scan"), json=payload, headers=self._headers(token))

    def summary(self, project_id: int, token: str) -> requests.Response:
        return self.client.get(self._path(project_id, "/summary"), headers=self._headers(token))

    def findings(self, project_id: int, token: str, **params) -> requests.Response:
        return self.client.get(self._path(project_id, "/findings"), params=params, headers=self._headers(token))

    def finding(self, project_id: int, finding_id: int, token: str) -> requests.Response:
        return self.client.get(self._path(project_id, f"/findings/{finding_id}"), headers=self._headers(token))

    def review(self, project_id: int, finding_id: int, token: str) -> requests.Response:
        return self.client.post(self._path(project_id, f"/findings/{finding_id}/review"),
                                headers=self._headers(token))

    def update_status(self, project_id: int, finding_id: int, token: str, status: str) -> requests.Response:
        return self.client.put(self._path(project_id, f"/findings/{finding_id}/status"),
                               json={"status": status}, headers=self._headers(token))

    def ignore(self, project_id: int, finding_id: int, token: str) -> requests.Response:
        return self.client.post(self._path(project_id, f"/findings/{finding_id}/ignore"),
                                headers=self._headers(token))

    def restore(self, project_id: int, finding_id: int, token: str) -> requests.Response:
        return self.client.post(self._path(project_id, f"/findings/{finding_id}/restore"),
                                headers=self._headers(token))

    def create_issue(self, project_id: int, finding_id: int, token: str) -> requests.Response:
        return self.client.post(self._path(project_id, f"/findings/{finding_id}/issue"),
                                headers=self._headers(token))

    def runs(self, project_id: int, token: str, page: int = 0, size: int = 20) -> requests.Response:
        return self.client.get(self._path(project_id, "/runs"), params={"page": page, "size": size},
                               headers=self._headers(token))

    def run(self, project_id: int, run_id: int, token: str, since=None) -> requests.Response:
        params = {} if since is None else {"since": since}
        return self.client.get(self._path(project_id, f"/runs/{run_id}"), params=params,
                               headers=self._headers(token))

    def stop_run(self, project_id: int, run_id: int, token: str) -> requests.Response:
        return self.client.post(self._path(project_id, f"/runs/{run_id}/stop"), headers=self._headers(token))


def _fetch_findings(api: SecurityApi, project_id: int, token: str) -> list:
    """优先用 SECURITY_FINDING_ID 指定的发现，否则取发现列表首页。"""
    wanted = _env("SECURITY_FINDING_ID")
    if wanted:
        try:
            resp = api.finding(project_id, int(wanted), token)
        except ValueError:
            resp = None
        if resp is not None and resp.status_code == 200:
            return [_json(resp)]
    resp = api.findings(project_id, token, page=0, size=100)
    assert resp.status_code == 200, f"读取安全发现列表失败：{resp.status_code} {resp.text[:300]}"
    return _json(resp).get("content") or []


def _pick_repo(api: SecurityApi, project_id: int, token: str):
    resp = api.scan_options(project_id, token)
    assert resp.status_code == 200, f"读取扫描选项失败：{resp.status_code} {resp.text[:300]}"
    repos = _json(resp).get("repos") or []
    wanted = _env("SECURITY_SCAN_REPO_NAME")
    if wanted:
        repos = [r for r in repos if wanted in str(r.get("name") or "")]
    if not repos:
        pytest.skip("项目内没有可扫描的源码仓（role=source 且 status=ready）：请先准备代码仓")
    repo = repos[0]
    branches = [b for b in (repo.get("branches") or []) if b]
    ref = _env("SECURITY_SCAN_REF") or (branches[0] if branches else repo.get("defaultBranch"))
    return repo, ref


# ---------------------------------------------------------------- fixtures

@pytest.fixture(scope="session")
def api_base() -> str:
    try:
        return api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def security_api(api_base) -> SecurityApi:
    return SecurityApi(api_base)


@pytest.fixture(scope="session")
def project_id() -> int:
    value = _env("PROJECT_ID")
    if not value:
        pytest.skip("缺少环境变量 PROJECT_ID：请在「环境管理」配置被测项目 id")
    try:
        return int(value)
    except ValueError:
        pytest.skip(f"PROJECT_ID 不是合法整数：{value!r}")


@pytest.fixture(scope="session")
def admin_token(api_base) -> str:
    token = _resolve_token(api_base, "ADMIN")
    if not token:
        pytest.skip("缺少 ADMIN_TOKEN 或 ADMIN_USERNAME/ADMIN_PASSWORD：请配置项目管理员凭据")
    return token


@pytest.fixture(scope="session")
def member_token(api_base) -> str:
    token = _resolve_token(api_base, "MEMBER")
    if not token:
        pytest.skip("缺少 MEMBER_TOKEN 或 MEMBER_USERNAME/MEMBER_PASSWORD：请配置仅有项目成员角色的账号")
    return token


@pytest.fixture()
def ctx() -> dict:
    """场景内共享数据（每个场景一份）。"""
    return {}


# ---------------------------------------------------------------- Given

@given("我以项目管理员身份登录安全扫描接口")
def _given_admin_login(admin_token, ctx):
    ctx["admin_token"] = admin_token


@given("项目存在可扫描的源码仓与分支")
def _given_scannable_repo(security_api, project_id, admin_token, ctx):
    repo, ref = _pick_repo(security_api, project_id, admin_token)
    ctx["repo"] = repo
    ctx["ref"] = ref


@given("项目已存在至少一条安全发现")
def _given_any_finding(security_api, project_id, admin_token, ctx):
    rows = _fetch_findings(security_api, project_id, admin_token)
    if not rows:
        pytest.skip("项目内没有安全发现数据：请先执行一次安全扫描或配置 SECURITY_FINDING_ID")
    ctx["finding"] = rows[0]


@given("项目已存在未关联问题单的安全发现")
def _given_unlinked_finding(security_api, project_id, admin_token, ctx):
    rows = _fetch_findings(security_api, project_id, admin_token)
    candidates = [r for r in rows if not r.get("issueId")]
    if not candidates:
        pytest.skip("项目内没有未关联问题单的安全发现：请先执行扫描或清理已有问题单关联")
    ctx["finding"] = candidates[0]


@given("项目已有扫描运行记录")
def _given_scan_runs(security_api, project_id, admin_token, ctx):
    resp = security_api.runs(project_id, admin_token, page=0, size=100)
    assert resp.status_code == 200, f"读取扫描运行历史失败：{resp.status_code} {resp.text[:300]}"
    rows = _json(resp).get("content") or []
    if not rows:
        pytest.skip("项目内没有扫描运行记录：请先触发一次安全扫描")
    ctx["run"] = rows[0]


# ---------------------------------------------------------------- When

@when("我对指定仓库或分支发起安全扫描")
def _when_start_scan(security_api, project_id, admin_token, ctx):
    payload = {"repoId": ctx["repo"]["id"]}
    if ctx.get("ref"):
        payload["ref"] = ctx["ref"]
    ctx["scan_payload"] = payload
    ctx["response"] = security_api.start_scan(project_id, admin_token, payload)


@when("我查看安全扫描概览")
def _when_view_summary(security_api, project_id, admin_token, ctx):
    ctx["response"] = security_api.summary(project_id, admin_token)


@when("我按该发现的严重程度、状态、复核结论与关键词组合筛选安全发现")
def _when_filter_findings(security_api, project_id, admin_token, ctx):
    finding = ctx["finding"]
    filters = {"page": 0, "size": 50}
    if finding.get("repoId") is not None:
        filters["repoId"] = finding["repoId"]
    if finding.get("severity"):
        filters["severity"] = finding["severity"]
    if finding.get("status"):
        filters["status"] = finding["status"]
    if finding.get("aiVerdict"):
        filters["verdict"] = finding["aiVerdict"]
    package_name = str(finding.get("packageName") or "").strip()
    if package_name:
        filters["q"] = package_name[:4]
    ctx["filters"] = filters
    ctx["response"] = security_api.findings(project_id, admin_token, **filters)


@when("我对该安全发现触发 AI 复核")
def _when_review_finding(security_api, project_id, admin_token, ctx):
    ctx["review_response"] = security_api.review(project_id, ctx["finding"]["id"], admin_token)


@when(parsers.parse('我把该安全发现状态手动改为 "{status}"'))
def _when_update_finding_status(security_api, project_id, admin_token, ctx, status):
    ctx["response"] = security_api.update_status(project_id, ctx["finding"]["id"], admin_token, status)


@when("我忽略该安全发现")
def _when_ignore_finding(security_api, project_id, admin_token, ctx):
    ctx["response"] = security_api.ignore(project_id, ctx["finding"]["id"], admin_token)
    if ctx["response"].status_code == 200:
        ctx["finding"] = _json(ctx["response"])


@when("我恢复该安全发现")
def _when_restore_finding(security_api, project_id, admin_token, ctx):
    ctx["response"] = security_api.restore(project_id, ctx["finding"]["id"], admin_token)
    if ctx["response"].status_code == 200:
        ctx["finding"] = _json(ctx["response"])


@when("我把该安全发现转为问题单")
def _when_create_issue(security_api, project_id, admin_token, ctx):
    ctx["response"] = security_api.create_issue(project_id, ctx["finding"]["id"], admin_token)


@when("我再次把该安全发现转为问题单")
def _when_create_issue_again(security_api, project_id, admin_token, ctx):
    ctx["response"] = security_api.create_issue(project_id, ctx["finding"]["id"], admin_token)


@when("我查看扫描运行历史")
def _when_view_runs(security_api, project_id, admin_token, ctx):
    ctx["response"] = security_api.runs(project_id, admin_token, page=0, size=10)


@when("我按偏移量增量拉取该运行的日志")
def _when_fetch_log_delta(security_api, project_id, admin_token, ctx):
    run_id = ctx["run"]["id"]
    full = security_api.run(project_id, run_id, admin_token)
    assert full.status_code == 200, f"读取扫描运行详情失败：{full.status_code} {full.text[:300]}"
    full_log = _json(full).get("log") or ""
    offset = len(full_log) // 2
    ctx["full_log"] = full_log
    ctx["offset"] = offset
    ctx["response"] = security_api.run(project_id, run_id, admin_token, since=offset)


@when("我停止该扫描运行")
def _when_stop_run(security_api, project_id, admin_token, ctx):
    ctx["run_before_status"] = ctx["run"]["status"]
    ctx["response"] = security_api.stop_run(project_id, ctx["run"]["id"], admin_token)


@when("我以仅有项目成员身份的账号发起安全扫描")
def _when_member_start_scan(security_api, project_id, member_token, ctx):
    payload = {}
    repo = ctx.get("repo") or {}
    if repo.get("id") is not None:
        payload["repoId"] = repo["id"]
    if ctx.get("ref"):
        payload["ref"] = ctx["ref"]
    ctx["response"] = security_api.start_scan(project_id, member_token, payload)


@when("我以仅有项目成员身份的账号复核该安全发现")
def _when_member_review(security_api, project_id, member_token, ctx):
    ctx["response"] = security_api.review(project_id, ctx["finding"]["id"], member_token)


# ---------------------------------------------------------------- Then

@then(parsers.parse("接口响应状态码为 {expected:d}"))
def _then_status_code(ctx, expected):
    resp = ctx["response"]
    assert resp.status_code == expected, (
        f"期望状态码 {expected}，实际 {resp.status_code}；响应体：{resp.text[:500]}"
    )


@then("扫描响应返回本次创建的扫描运行记录")
def _then_scan_runs_created(ctx):
    body = _json(ctx["response"])
    runs = body.get("runs") or []
    assert runs, f"扫描响应未返回 run 列表：{body}"
    assert body.get("started") == len(runs), f"started 与实际 run 数量不一致：{body}"
    payload = ctx["scan_payload"]
    for run in runs:
        assert run.get("repoId") == payload["repoId"], f"扫描运行仓库与请求不一致：{run}"
        assert run.get("trigger") == "manual", f"手动扫描的触发方式应为 manual：{run}"
        assert run.get("status") in RUN_STATUSES, f"扫描运行状态不在契约内：{run.get('status')}"
        if payload.get("ref"):
            assert run.get("ref") == payload["ref"], f"扫描运行分支与请求不一致：{run}"


@then("概览应包含按严重程度的统计与最新扫描运行信息")
def _then_summary_body(ctx):
    body = _json(ctx["response"])
    assert isinstance(body.get("total"), int), f"total 应为整数：{body}"
    by_severity = body.get("bySeverity") or {}
    for key in ("critical", "high", "medium", "low", "unknown"):
        assert isinstance(by_severity.get(key), int), f"bySeverity 缺少 {key}：{by_severity}"
    assert sum(by_severity.values()) == body["total"], f"按严重程度统计与 total 不一致：{body}"
    for key in ("pendingReview", "withIssue", "resolved"):
        assert isinstance(body.get(key), int), f"{key} 应为整数：{body}"
    assert body.get("canReview") is True, f"项目管理员应可复核安全发现：{body}"
    for key in ("canManage", "canConfigure"):
        assert isinstance(body.get(key), bool), f"{key} 应为布尔值：{body}"
    latest = body.get("latestRun")
    if latest is not None:
        for key in ("id", "repoId", "status", "trigger"):
            assert key in latest, f"latestRun 缺少字段 {key}：{latest}"
        assert latest["status"] in RUN_STATUSES, f"最新扫描运行状态不在契约内：{latest}"


@then("返回结果都符合筛选条件且包含该发现")
def _then_filtered_findings(ctx):
    body = _json(ctx["response"])
    filters = ctx["filters"]
    assert body.get("page") == filters["page"], f"page 回显不一致：{body}"
    assert body.get("size") == filters["size"], f"size 回显不一致：{body}"
    total = body.get("total")
    assert isinstance(total, int) and total >= 1, f"筛选结果总数异常：{body}"
    rows = body.get("content") or []
    assert rows, "筛选结果为空，但期望命中先前选定的安全发现"
    for row in rows:
        if "repoId" in filters:
            assert row.get("repoId") == filters["repoId"], f"仓库筛选未生效：{row}"
        if "severity" in filters:
            assert str(row.get("severity") or "").lower() == filters["severity"].lower(), f"严重程度筛选未生效：{row}"
        if "status" in filters:
            assert str(row.get("status") or "").lower() == filters["status"].lower(), f"状态筛选未生效：{row}"
        if "verdict" in filters:
            assert str(row.get("aiVerdict") or "").lower() == filters["verdict"].lower(), f"复核结论筛选未生效：{row}"
        if "q" in filters:
            needles = [row.get("packageName"), row.get("cveId"), row.get("osvId"), row.get("manifestPath")]
            assert any(n and filters["q"].lower() in str(n).lower() for n in needles), f"关键词筛选未生效：{row}"
    matched_ids = {row.get("id") for row in rows}
    assert ctx["finding"]["id"] in matched_ids, (
        f"筛选结果应包含先前选定的安全发现 {ctx['finding']['id']}，实际返回 {sorted(matched_ids)}"
    )


@then("复核结果应为已记录的 AI 结论或符合契约的拒绝提示")
def _then_review_result(ctx):
    resp = ctx["review_response"]
    body = _json(resp)
    if resp.status_code == 200:
        verdict = body.get("aiVerdict")
        assert verdict in AI_VERDICT_TO_STATUS, f"AI 结论不在契约枚举内：{verdict}"
        assert body.get("status") == AI_VERDICT_TO_STATUS[verdict], (
            f"AI 结论与安全发现状态不一致：{body.get('status')} / {verdict}"
        )
        ctx["finding"] = body
        return
    if resp.status_code == 400:
        error = str(body.get("error") or "")
        assert error in REVIEW_REJECT_MESSAGES, f"400 拒绝理由不在契约内：{error!r}"
        return
    if resp.status_code == 500:
        error = str(body.get("error") or "")
        assert AI_PROVIDER_MISSING in error, f"500 应提示 AI 供应商未配置：{error!r}"
        return
    raise AssertionError(f"复核接口返回未预期的状态码 {resp.status_code}：{resp.text[:300]}")


@then(parsers.parse('修改后的状态为 "{expected}" 且已记录解决时间'))
def _then_status_with_resolved_at(ctx, expected):
    body = _json(ctx["response"])
    assert body.get("status") == expected, f"期望状态 {expected}，实际 {body.get('status')}"
    assert body.get("status") in FINDING_STATUSES, f"状态不在契约枚举内：{body.get('status')}"
    assert body.get("resolvedAt"), f"状态 {expected} 应记录 resolvedAt：{body}"
    ctx["finding"] = body


@then(parsers.parse('修改后的状态为 "{expected}" 且未记录解决时间'))
def _then_status_without_resolved_at(ctx, expected):
    body = _json(ctx["response"])
    assert body.get("status") == expected, f"期望状态 {expected}，实际 {body.get('status')}"
    assert body.get("resolvedAt") is None, f"状态 {expected} 不应保留 resolvedAt：{body}"
    ctx["finding"] = body


@then(parsers.parse('该安全发现状态为 "{expected}"'))
def _then_finding_status(ctx, expected):
    body = _json(ctx["response"])
    assert body.get("status") == expected, f"期望安全发现状态 {expected}，实际 {body.get('status')}"
    ctx["finding"] = body


@then("该安全发现状态为恢复后的预期状态")
def _then_restored_status(ctx):
    body = _json(ctx["response"])
    expected = "affected" if ctx["finding"].get("aiVerdict") == "affected" else "candidate"
    assert body.get("status") == expected, (
        f"恢复后应回到 {expected}（aiVerdict={ctx['finding'].get('aiVerdict')}），实际 {body.get('status')}"
    )


@then("响应返回的问题单号非空且写回安全发现")
def _then_issue_linked(security_api, project_id, admin_token, ctx):
    body = _json(ctx["response"])
    assert body.get("issueId"), f"响应未返回 issueId：{body}"
    assert body.get("issueNo"), f"响应未返回 issueNo：{body}"
    detail = security_api.finding(project_id, ctx["finding"]["id"], admin_token)
    assert detail.status_code == 200, f"读取安全发现详情失败：{detail.status_code} {detail.text[:300]}"
    detail_body = _json(detail)
    assert detail_body.get("issueId") == body["issueId"], f"发现未写回 issueId：{detail_body}"
    assert detail_body.get("issueNo") == body["issueNo"], f"发现未写回 issueNo：{detail_body}"


@then("运行历史按 id 倒序分页返回")
def _then_runs_paged(ctx):
    body = _json(ctx["response"])
    rows = body.get("content") or []
    assert rows, f"运行历史为空：{body}"
    ids = [row.get("id") for row in rows]
    assert ids == sorted(ids, reverse=True), f"运行历史未按 id 倒序：{ids}"
    assert body.get("page") == 0 and body.get("size") == 10, f"分页回显不一致：{body}"
    total = body.get("total")
    assert isinstance(total, int) and total >= len(rows), f"total 异常：{body}"
    for row in rows:
        assert row.get("status") in RUN_STATUSES, f"运行状态不在契约内：{row}"
        assert "trigger" in row and "repoId" in row, f"运行记录缺少 trigger/repoId：{row}"
    ctx["run"] = rows[0]


@then("增量日志与全量日志偏移一致")
def _then_log_delta(ctx):
    body = _json(ctx["response"])
    full_log = ctx["full_log"]
    offset = ctx["offset"]
    delta = body.get("logDelta")
    assert isinstance(delta, str), f"since 参数生效时应返回 logDelta：{body}"
    assert delta.startswith(full_log[offset:]), "增量日志与同一偏移处的全量日志不一致"
    assert body.get("nextOffset") == body.get("logLength") == offset + len(delta), (
        f"nextOffset/logLength 与 logDelta 长度不一致：{body}"
    )
    assert "log" not in body, "since 参数生效时不应再返回全量 log"


@then("该扫描运行状态为已停止或保持终态")
def _then_run_stopped(security_api, project_id, admin_token, ctx):
    body = _json(ctx["response"])
    before = ctx["run_before_status"]
    after = body.get("status")
    assert after in RUN_STATUSES, f"扫描运行状态不在契约内：{after}"
    if before != "running":
        assert after == before, f"终态运行停止后状态不应变化：{before} -> {after}"
        return
    assert after in {"running", "stopped", "success", "failed"}, f"运行中扫描停止后状态异常：{after}"
    if after == "stopped":
        assert body.get("finishedAt"), f"已停止的扫描应记录结束时间：{body}"
        return
    if after == "running":
        detail = security_api.run(project_id, ctx["run"]["id"], admin_token)
        assert detail.status_code == 200, f"读取扫描运行详情失败：{detail.status_code}"
        log = _json(detail).get("log") or ""
        assert "停止请求" in log, "运行中的扫描收到停止请求后应在日志中提示"


@then(parsers.parse('响应错误提示包含 "{text}"'))
def _then_error_contains(ctx, text):
    body = _json(ctx["response"])
    error = str(body.get("error") or "")
    assert text in error, f"期望错误提示包含 {text!r}，实际 {error!r}"
