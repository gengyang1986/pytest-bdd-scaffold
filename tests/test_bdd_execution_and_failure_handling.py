"""BDD 执行与失败处理步骤（pytest-bdd + api/client.py 的 ApiClient）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/BddExecutionController.java
  src/main/java/com/lambdatest/app/testexec/BddExecutionService.java
  src/main/java/com/lambdatest/app/testexec/BddArtifactService.java
  src/main/java/com/lambdatest/app/testexec/BddFailureAnalysisService.java

环境配置（全部由「环境管理」提供，代码内无硬编码地址/账号/令牌/数据）：
  API_BASE_URL 或 UI_BASE_URL/BASE_URL   后端接口地址（自动补 /api）
  API_TOKEN（或 BDD_API_TOKEN）          satoken 登录令牌
  BDD_PROJECT_ID                         执行所属项目 id
  BDD_TEST_CASE_IDS                      可执行的 BDD 测试用例 id（逗号分隔）
  BDD_ENVIRONMENT_ID                     可选，执行使用的接口测试环境
  BDD_FAILED_RUN_ID                      可选，一次包含失败场景的历史执行 id
  BDD_ARTIFACT_RUN_ID                    可选，一次已采集附件的执行 id（缺省回落 BDD_FAILED_RUN_ID）
  BDD_AI_PROVIDER_ID / BDD_AI_MODEL_ID   可选，失败归因使用的模型供应商 / 模型
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env

# 基于当前文件位置解析 feature 路径，避免工作目录不同导致 FileNotFoundError
FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "bdd_execution_and_failure_handling.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

SHANGHAI = timezone(timedelta(hours=8))  # 服务端 scheduledAt 统一按 Asia/Shanghai 落库
QUEUED = "queued"
SCHEDULED = "scheduled"
CANCELED = "canceled"
TERMINAL = {"passed", "failed", "canceled", "timeout", "error"}
FAILED_STATUSES = {"failed", "error"}
ARTIFACT_TYPES = {"screenshot", "video", "trace"}
VERDICTS = {"bug", "testcase", "environment", "flaky"}
CONFIDENCES = {"low", "medium", "high"}
# 一键动作在结论与建议不匹配时由服务端给出的可读拒绝原因（AI 输出存在天然不确定性）
KNOWN_REJECTIONS = (
    "当前结论不支持该操作",
    "分析结果没有可用的用例修改建议",
    "AI 未给出测试代码修改内容",
    "缺少场景下标",
    "缺少分析结果",
    "只能处理失败或出错场景",
    "失败场景不存在",
)


# --------------------------------------------------------------------------- 环境解析


def _api_base_url() -> str:
    base = env.get("API_BASE_URL")
    if base:
        base = base.rstrip("/")
        return base if base.endswith("/api") else base + "/api"
    ui = env.get("UI_BASE_URL") or env.get("BASE_URL")
    if not ui:
        pytest.skip("缺少 API_BASE_URL（或 UI_BASE_URL/BASE_URL）：请在「环境管理」配置后端接口地址")
    return ui.rstrip("/") + "/api"


def _require_project_id() -> int:
    raw = env.get("BDD_PROJECT_ID")
    if not raw:
        pytest.skip("缺少 BDD_PROJECT_ID：请在「环境管理」配置要执行 BDD 测试的项目 id")
    return int(raw)


def _case_ids() -> list[int]:
    raw = env.get("BDD_TEST_CASE_IDS")
    if not raw:
        pytest.skip("缺少 BDD_TEST_CASE_IDS：请配置项目内已推送 BDD 测试代码的用例 id（逗号分隔）")
    ids = [int(x) for x in raw.replace(" ", "").split(",") if x]
    if not ids:
        pytest.skip("BDD_TEST_CASE_IDS 未配置有效的用例 id")
    return ids


def _optional_int(name: str):
    raw = env.get(name)
    return int(raw) if raw and raw.strip() else None


# --------------------------------------------------------------------------- 通用工具


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        raise AssertionError(f"响应不是 JSON（status={resp.status_code}）：{resp.text[:500]}")


def _json_ok(resp, what: str):
    assert resp.status_code == 200, f"{what} 期望 200，实际 {resp.status_code}：{resp.text[:500]}"
    return _json(resp)


def _parse_dt(value) -> datetime:
    return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))


def _iso_in_minutes(minutes: int) -> str:
    return (datetime.now().astimezone() + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _selected_scenarios(detail: dict) -> list[dict]:
    """详情里的已选场景：优先 selectedScenariosJson（字符串），回退 scenarios 明细。"""
    raw = detail.get("selectedScenariosJson")
    if not raw:
        return detail.get("scenarios") or []
    if isinstance(raw, list):
        return raw
    return json.loads(raw)


class BddExecutionApi:
    """BDD 执行相关接口的最小封装（step 只做编排与断言）。"""

    def __init__(self, client: ApiClient, project_id: int):
        self.client = client
        self.project_id = project_id
        self.created_runs: list[int] = []  # 供 teardown 取消未结束的执行，避免残留

    @property
    def executions(self) -> str:
        return f"/projects/{self.project_id}/bdd-tests/executions"

    def create(self, test_case_ids, environment_id=None, scheduled_at=None, capture=None):
        body: dict = {"testCaseIds": list(test_case_ids)}
        if environment_id is not None:
            body["environmentId"] = environment_id
        if scheduled_at is not None:
            body["scheduledAt"] = scheduled_at
        if capture is not None:
            body.update(capture)
        resp = self.client.post(self.executions, json=body)
        if resp.status_code == 201:
            run_id = _json(resp).get("id")
            if run_id is not None:
                self.created_runs.append(run_id)
        return resp

    def list_runs(self, test_case_id=None):
        params = {"testCaseId": test_case_id} if test_case_id is not None else None
        return self.client.get(self.executions, params=params)

    def get_run(self, run_id):
        return self.client.get(f"{self.executions}/{run_id}")

    def cancel(self, run_id):
        return self.client.post(f"{self.executions}/{run_id}/cancel")

    def rerun_failed(self, run_id):
        resp = self.client.post(f"{self.executions}/{run_id}/rerun-failed")
        if resp.status_code == 201:
            run_id_new = _json(resp).get("id")
            if run_id_new is not None:
                self.created_runs.append(run_id_new)
        return resp

    def artifacts(self, run_id):
        return self.client.get(f"{self.executions}/{run_id}/artifacts")

    def download_artifact(self, run_id, artifact_id):
        return self.client.get(f"{self.executions}/{run_id}/artifacts/{artifact_id}")

    def analyze(self, run_id, payload):
        return self.client.post(f"{self.executions}/{run_id}/analyze", json=payload)

    def action(self, run_id, kind, payload):
        return self.client.post(f"{self.executions}/{run_id}/analyze/actions/{kind}", json=payload)


# --------------------------------------------------------------------------- fixtures


@pytest.fixture(scope="session")
def api_base_url() -> str:
    return _api_base_url()


@pytest.fixture(scope="session")
def auth_token() -> str:
    token = env.get("API_TOKEN") or env.get("BDD_API_TOKEN")
    if not token:
        pytest.skip("缺少 API_TOKEN（satoken）：请在「环境管理」配置已登录用户的令牌")
    return token


@pytest.fixture
def bdd_api(api_base_url, auth_token):
    client = ApiClient(base_url=api_base_url)
    client.session.headers.update({"satoken": auth_token, "Accept": "application/json"})
    api = BddExecutionApi(client, _require_project_id())
    yield api
    # 清理：只取消本用例创建且仍未结束的执行，不影响历史数据
    for run_id in api.created_runs:
        try:
            detail = api.get_run(run_id)
            if detail.status_code != 200:
                continue
            if _json(detail).get("status") in TERMINAL:
                continue
            api.cancel(run_id)
        except Exception:  # 清理失败不影响断言结论
            continue


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


def _any_run_id(bdd_api: BddExecutionApi, ctx: dict) -> int:
    """拿一个可用的执行记录 id：优先历史失败执行，否则现建一个定时执行（不会真正运行）。"""
    if ctx.get("failed_run_id"):
        return ctx["failed_run_id"]
    if ctx.get("run_id"):
        return ctx["run_id"]
    resp = bdd_api.create(_case_ids(), environment_id=ctx.get("environment_id"),
                          scheduled_at=_iso_in_minutes(45))
    assert resp.status_code == 201, f"前置创建执行失败：{resp.status_code} {resp.text[:300]}"
    run_id = _json(resp)["id"]
    ctx["run_id"] = run_id
    return run_id


# --------------------------------------------------------------------------- Given


@given("项目内已存在可执行的 BDD 测试用例")
def _given_executable_cases(bdd_api, ctx):
    ctx["case_ids"] = _case_ids()
    ctx["environment_id"] = _optional_int("BDD_ENVIRONMENT_ID")


@given("项目内已存在一次包含失败场景的历史执行")
def _given_failed_run(bdd_api, ctx):
    run_id = _optional_int("BDD_FAILED_RUN_ID")
    if run_id is None:
        pytest.skip("缺少 BDD_FAILED_RUN_ID：请配置一次包含失败场景的历史执行记录 id")
    detail = _json_ok(bdd_api.get_run(run_id), "查询历史执行详情")
    failed = [s for s in (detail.get("scenarios") or [])
              if str(s.get("status") or "").lower() in FAILED_STATUSES]
    if not failed:
        pytest.skip(f"执行记录 {run_id} 没有失败/出错场景，跳过失败相关断言")
    ctx["failed_run_id"] = run_id
    ctx["failed_run"] = detail
    ctx["failed_scenario"] = failed[0]


@given("项目内已存在一次采集了执行附件的执行记录")
def _given_artifact_run(bdd_api, ctx):
    run_id = _optional_int("BDD_ARTIFACT_RUN_ID") or _optional_int("BDD_FAILED_RUN_ID")
    if run_id is None:
        pytest.skip("缺少 BDD_ARTIFACT_RUN_ID/BDD_FAILED_RUN_ID：请配置一次采集了截图/视频/Trace 的执行 id")
    body = _json_ok(bdd_api.artifacts(run_id), "查询附件清单")
    if not (body.get("items") or []):
        pytest.skip(f"执行记录 {run_id} 没有采集到执行附件，跳过下载断言")
    ctx["artifact_run_id"] = run_id
    ctx["artifacts"] = body["items"]


@given("测试环境已配置可用的模型供应商")
def _given_ai_provider(ctx):
    provider_id = _optional_int("BDD_AI_PROVIDER_ID")
    if provider_id is None:
        pytest.skip("缺少 BDD_AI_PROVIDER_ID：请配置「模型设置」中已启用的供应商 id")
    ctx["provider_id"] = provider_id


# --------------------------------------------------------------------------- When：创建执行


@when("我选择项目内的测试用例并开启截图、视频与 Trace 采集后启动执行")
def _when_start_with_capture(bdd_api, ctx):
    ctx["response"] = bdd_api.create(
        ctx["case_ids"],
        environment_id=ctx.get("environment_id"),
        capture={
            "captureScreenshot": True,
            "captureVideo": True,
            "captureTrace": True,
            "captureFailedOnly": False,
        },
    )


@when("我用所选测试用例启动一次默认执行")
def _when_start_default(bdd_api, ctx):
    ctx["response"] = bdd_api.create(ctx["case_ids"], environment_id=ctx.get("environment_id"))


@when(parsers.parse("我把执行时间设置为 {minutes:d} 分钟之后并启动执行"))
def _when_start_scheduled(bdd_api, ctx, minutes):
    ctx["scheduled_at"] = _iso_in_minutes(minutes)
    ctx["response"] = bdd_api.create(ctx["case_ids"],
                                     environment_id=ctx.get("environment_id"),
                                     scheduled_at=ctx["scheduled_at"])


@when("我用空的测试用例列表启动执行")
def _when_start_without_cases(bdd_api, ctx):
    ctx["response"] = bdd_api.create([])


@when("我不携带令牌查询执行记录列表")
def _when_list_without_token(api_base_url, ctx):
    anonymous = ApiClient(base_url=api_base_url)  # 不带 satoken
    ctx["response"] = anonymous.get(f"/projects/{_require_project_id()}/bdd-tests/executions")


# --------------------------------------------------------------------------- When：查询 / 取消 / 重跑


@when("我取消刚创建的执行记录")
def _when_cancel_created(bdd_api, ctx):
    run_id = ctx["response"].json().get("id") if "run_id" not in ctx else ctx["run_id"]
    if run_id is None:
        run_id = _json(ctx["response"])["id"]
    ctx["run_id"] = run_id
    ctx["status_before_cancel"] = _json_ok(bdd_api.get_run(run_id), "查询取消前的执行状态").get("status")
    ctx["cancel_response"] = bdd_api.cancel(run_id)


@when("我基于该历史执行只重跑失败场景")
def _when_rerun_failed(bdd_api, ctx):
    ctx["rerun_response"] = bdd_api.rerun_failed(ctx["failed_run_id"])


@when("我基于刚创建的定时执行重跑失败场景")
def _when_rerun_failed_of_scheduled(bdd_api, ctx):
    ctx["rerun_response"] = bdd_api.rerun_failed(ctx["run_id"])


# --------------------------------------------------------------------------- When：附件


@when("我查询该执行记录的附件清单")
def _when_list_artifacts(bdd_api, ctx):
    ctx["artifacts_response"] = bdd_api.artifacts(ctx["artifact_run_id"])


@when("我依次下载清单中的截图、视频与 Trace 附件")
def _when_download_artifacts(bdd_api, ctx):
    run_id = ctx["artifact_run_id"]
    ctx["downloads"] = {
        item["id"]: bdd_api.download_artifact(run_id, item["id"])
        for item in _json_ok(ctx["artifacts_response"], "查询附件清单").get("items") or []
    }


# --------------------------------------------------------------------------- When：AI 归因


@when("我在未指定模型供应商的情况下分析失败场景")
def _when_analyze_without_provider(bdd_api, ctx):
    ctx["response"] = bdd_api.analyze(_any_run_id(bdd_api, ctx), {"scenarioIndex": 0})


@when("我在缺少场景下标的情况下请求一键生成问题单")
def _when_issue_without_scenario_index(bdd_api, ctx):
    ctx["response"] = bdd_api.action(_any_run_id(bdd_api, ctx), "issue",
                                     {"analysis": {"verdict": "bug"}})


@when("我在缺少分析结果的情况下请求一键修复测试代码")
def _when_fix_code_without_analysis(bdd_api, ctx):
    ctx["response"] = bdd_api.action(_any_run_id(bdd_api, ctx), "fix-code", {})


@when("我分析该失败场景")
def _when_analyze_failed_scenario(bdd_api, ctx):
    scenario = ctx["failed_scenario"]
    payload = {"providerId": ctx["provider_id"], "scenarioIndex": scenario.get("scenarioIndex")}
    if scenario.get("testCaseId") is not None:
        payload["testCaseId"] = scenario["testCaseId"]
    model_id = env.get("BDD_AI_MODEL_ID")
    if model_id:
        payload["modelId"] = model_id
    ctx["analysis_response"] = bdd_api.analyze(ctx["failed_run_id"], payload)


@when("我基于分析结果执行一键生成动作")
def _when_run_analysis_action(bdd_api, ctx):
    analysis = ctx["analysis"]
    scenario = ctx["failed_scenario"]
    payload = {"analysis": analysis, "scenarioIndex": scenario.get("scenarioIndex")}
    if scenario.get("testCaseId") is not None:
        payload["testCaseId"] = scenario["testCaseId"]
    verdict = str(analysis.get("verdict") or "")
    if verdict == "bug":
        kind = "issue"
    elif verdict == "testcase":
        kind = "fix-case"
    else:
        kind = "fix-code"
        payload = {"analysis": analysis}  # fix-code 是 run 级动作，不需要场景下标
    ctx["action_kind"] = kind
    ctx["action_response"] = bdd_api.action(ctx["failed_run_id"], kind, payload)


# --------------------------------------------------------------------------- Then：通用断言


@then(parsers.parse("接口应返回 {status:d} 并提示包含 \"{keyword}\""))
def _then_status_and_keyword(ctx, status, keyword):
    resp = ctx["response"]
    assert resp.status_code == status, (
        f"期望状态码 {status}，实际 {resp.status_code}；响应内容：{resp.text[:500]}"
    )
    body = _json(resp)
    message = str(body.get("error") or body.get("message") or "")
    assert keyword in message, f"提示中未包含 {keyword!r}，实际 {message!r}"


@then(parsers.parse("接口应返回状态码 {status:d}"))
def _then_status_code(ctx, status):
    resp = ctx["response"]
    assert resp.status_code == status, f"期望状态码 {status}，实际 {resp.status_code}：{resp.text[:300]}"


# --------------------------------------------------------------------------- Then：创建 / 定时


@then("执行创建应返回 201 且状态为排队中")
def _then_created_queued(ctx):
    resp = ctx["response"]
    assert resp.status_code == 201, f"创建执行期望 201，实际 {resp.status_code}：{resp.text[:500]}"
    body = _json(resp)
    assert body.get("id"), f"创建执行未返回 id：{body}"
    assert body.get("status") == QUEUED, f"立即执行的初始状态应为 {QUEUED}，实际 {body.get('status')}"
    ctx["run_id"] = body["id"]


@then("执行详情中的已选场景与所选测试用例一致")
def _then_selected_scenarios_match(bdd_api, ctx):
    detail = _json_ok(bdd_api.get_run(ctx["run_id"]), "查询执行详情")
    selected = _selected_scenarios(detail)
    ids = sorted({int(s["testCaseId"]) for s in selected if s.get("testCaseId") is not None})
    assert ids == sorted(ctx["case_ids"]), f"已选场景的用例与请求不一致：{ids} != {ctx['case_ids']}"
    # 截图/视频/Trace 开关保存在 run.capture_options_json（接口不回显），此处校验请求被接受且场景已落库；
    # 采集结果由「下载场景截图、视频与 Trace 附件」场景通过 artifacts 接口验证。
    assert detail.get("repoId") and detail.get("branch"), f"执行记录缺少测试仓信息：{detail}"


@then("执行创建应返回 201 且状态为已定时")
def _then_created_scheduled(ctx):
    resp = ctx["response"]
    assert resp.status_code == 201, f"创建定时执行期望 201，实际 {resp.status_code}：{resp.text[:500]}"
    body = _json(resp)
    assert body.get("id"), f"创建执行未返回 id：{body}"
    assert body.get("status") == SCHEDULED, f"定时执行的状态应为 {SCHEDULED}，实际 {body.get('status')}"
    assert body.get("startedAt") in (None, ""), f"定时执行不应立即开始：{body.get('startedAt')}"
    ctx["run_id"] = body["id"]


@then("定时执行记录的定时时间与请求一致")
def _then_scheduled_at_matches(ctx):
    body = _json(ctx["response"])
    actual = body.get("scheduledAt")
    assert actual, "定时执行未返回 scheduledAt"
    expected = _parse_dt(ctx["scheduled_at"]).astimezone(SHANGHAI).replace(tzinfo=None)
    got = _parse_dt(actual)
    if got.tzinfo is not None:
        got = got.astimezone(SHANGHAI).replace(tzinfo=None)
    assert abs((got - expected).total_seconds()) <= 2, f"定时时间不一致：期望 {expected}，实际 {got}"


# --------------------------------------------------------------------------- Then：列表 / 详情 / 进度


@then("执行列表应返回 200 且包含刚创建的执行记录")
def _then_list_contains_run(bdd_api, ctx):
    body = _json_ok(bdd_api.list_runs(), "查询执行列表")
    items = body.get("items")
    assert isinstance(items, list), f"执行列表结构异常：{body}"
    assert ctx["run_id"] in [item.get("id") for item in items], (
        f"执行列表未包含刚创建的记录 {ctx['run_id']}"
    )
    filtered = _json_ok(bdd_api.list_runs(test_case_id=ctx["case_ids"][0]), "按用例过滤执行列表")
    assert ctx["run_id"] in [item.get("id") for item in filtered.get("items") or []], (
        "按 testCaseId 过滤后未返回刚创建的记录"
    )


@then("执行详情应返回 200 并包含进度字段与场景级结果")
def _then_detail_progress_and_scenarios(bdd_api, ctx):
    detail = _json_ok(bdd_api.get_run(ctx["run_id"]), "查询执行详情")
    for key in ("id", "status", "phase", "totalCount", "completedCount",
                "currentScenarioName", "progressUpdatedAt", "scenarios"):
        assert key in detail, f"执行详情缺少进度/场景字段 {key}：{sorted(detail)}"
    total, completed = detail.get("totalCount"), detail.get("completedCount")
    assert total is None or (isinstance(total, int) and total >= 0), f"totalCount 非法：{total}"
    assert completed is None or (isinstance(completed, int) and completed >= 0), f"completedCount 非法：{completed}"
    if isinstance(total, int) and isinstance(completed, int):
        assert completed <= total, f"已完成场景数超过总数：{completed} > {total}"
    scenarios = detail.get("scenarios") or []
    assert isinstance(scenarios, list), f"场景级结果结构异常：{scenarios}"
    for row in scenarios:
        for key in ("scenarioIndex", "scenarioName", "status", "durationMs"):
            assert key in row, f"场景级结果缺少字段 {key}：{row}"


# --------------------------------------------------------------------------- Then：取消 / 重跑


@then("取消应返回 200 且状态为已取消")
def _then_canceled(ctx):
    resp = ctx["cancel_response"]
    assert resp.status_code == 200, f"取消期望 200，实际 {resp.status_code}：{resp.text[:500]}"
    body = _json(resp)
    if ctx.get("status_before_cancel") in TERMINAL:
        pytest.skip(f"执行在取消前已结束（{ctx['status_before_cancel']}），无法验证取消语义")
    assert body.get("status") == CANCELED, f"取消后状态应为 {CANCELED}，实际 {body.get('status')}"


@then("该执行记录应已有结束时间")
def _then_finished_at_set(bdd_api, ctx):
    detail = _json_ok(bdd_api.get_run(ctx["run_id"]), "查询取消后的执行详情")
    assert detail.get("finishedAt"), "取消后未写入 finishedAt"
    assert detail.get("status") == CANCELED, f"取消后落库状态应为 {CANCELED}，实际 {detail.get('status')}"


@then("重跑应返回 201 且生成新的执行记录")
def _then_rerun_created(ctx):
    resp = ctx["rerun_response"]
    assert resp.status_code == 201, f"重跑期望 201，实际 {resp.status_code}：{resp.text[:500]}"
    body = _json(resp)
    new_id = body.get("id")
    assert new_id, f"重跑未返回新执行记录 id：{body}"
    assert new_id != ctx["failed_run_id"], "重跑必须生成新的执行记录，不能复用原记录"
    assert body.get("status") == QUEUED, f"重跑记录初始状态应为 {QUEUED}，实际 {body.get('status')}"
    ctx["new_run_id"] = new_id


@then("新执行记录的已选场景只包含失败场景")
def _then_rerun_only_failed(bdd_api, ctx):
    detail = _json_ok(bdd_api.get_run(ctx["new_run_id"]), "查询重跑执行详情")
    selected = _selected_scenarios(detail)
    assert selected, "重跑记录没有选中任何场景"
    failed_keys = {
        (s.get("featurePath"), s.get("scenarioIndex"))
        for s in ctx["failed_run"].get("scenarios") or []
        if str(s.get("status") or "").lower() in FAILED_STATUSES
    }
    selected_keys = {(s.get("featurePath"), s.get("scenarioIndex")) for s in selected}
    extra = selected_keys - failed_keys
    assert not extra, f"重跑包含了非失败场景：{sorted(extra)}"


# --------------------------------------------------------------------------- Then：附件


@then("附件清单应返回 200 且包含场景与附件类型信息")
def _then_artifact_list(ctx):
    resp = ctx["artifacts_response"]
    assert resp.status_code == 200, f"附件清单期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    items = _json(resp).get("items")
    assert isinstance(items, list) and items, "附件清单为空"
    for item in items:
        assert item.get("type") in ARTIFACT_TYPES, f"未知附件类型：{item}"
        assert item.get("id"), f"附件缺少 id：{item}"
        assert item.get("runId") == ctx["artifact_run_id"], f"附件归属执行不一致：{item}"
        assert "scenarioIndex" in item and "scenarioName" in item, f"附件缺少场景信息：{item}"
        assert isinstance(item.get("sizeBytes"), int) and item["sizeBytes"] >= 0, f"附件大小非法：{item}"


@then("截图与视频附件应可内联下载且大小与清单一致")
def _then_screenshot_video_inline(ctx):
    items = {i["id"]: i for i in _json(ctx["artifacts_response"]).get("items") or []}
    for artifact_id, resp in ctx["downloads"].items():
        meta = items[artifact_id]
        if meta["type"] not in {"screenshot", "video"}:
            continue
        assert resp.status_code == 200, f"下载 {meta['type']} 附件期望 200，实际 {resp.status_code}"
        disposition = (resp.headers.get("Content-Disposition") or "").lower()
        assert disposition.startswith("inline"), f"{meta['type']} 附件应为 inline 下载，实际 {disposition!r}"
        assert len(resp.content) == meta["sizeBytes"], (
            f"附件大小与清单不一致：{len(resp.content)} != {meta['sizeBytes']}（{meta['fileName']}）"
        )


@then("Trace 附件应以附件形式下载且内容类型为 zip")
def _then_trace_attachment_zip(ctx):
    items = {i["id"]: i for i in _json(ctx["artifacts_response"]).get("items") or []}
    for artifact_id, resp in ctx["downloads"].items():
        meta = items[artifact_id]
        if meta["type"] != "trace":
            continue
        assert resp.status_code == 200, f"下载 Trace 期望 200，实际 {resp.status_code}"
        content_type = (resp.headers.get("Content-Type") or "").lower()
        assert "zip" in content_type, f"Trace 的 Content-Type 应为 zip，实际 {content_type!r}"
        disposition = (resp.headers.get("Content-Disposition") or "").lower()
        assert disposition.startswith("attachment"), f"Trace 应以 attachment 下载，实际 {disposition!r}"
        assert len(resp.content) == meta["sizeBytes"], (
            f"Trace 大小与清单不一致：{len(resp.content)} != {meta['sizeBytes']}"
        )


# --------------------------------------------------------------------------- Then：AI 归因


@then("分析结果应返回 200 且结论结构合法")
def _then_analysis_structure(ctx):
    resp = ctx["analysis_response"]
    assert resp.status_code == 200, f"AI 分析期望 200，实际 {resp.status_code}：{resp.text[:500]}"
    body = _json(resp)
    assert body.get("verdict") in VERDICTS, f"结论类型不合法：{body.get('verdict')}"
    assert body.get("confidence") in CONFIDENCES, f"置信度不合法：{body.get('confidence')}"
    assert isinstance(body.get("evidence"), list), f"evidence 应为数组：{body.get('evidence')}"
    assert "summary" in body and "rootCause" in body, f"分析结果缺少 summary/rootCause：{sorted(body)}"
    assert body.get("runId") == ctx["failed_run_id"], f"分析结果 runId 不一致：{body.get('runId')}"
    ctx["analysis"] = body


@then("一键生成动作应产出待审核产物或给出可读的拒绝原因")
def _then_analysis_action(ctx):
    resp = ctx["action_response"]
    kind = ctx["action_kind"]
    assert resp.status_code in (200, 201, 422), (
        f"一键动作（{kind}）期望 201/422，实际 {resp.status_code}：{resp.text[:500]}"
    )
    body = _json(resp)
    if resp.status_code in (200, 201):
        assert body.get("reviewType") in {"issue", "change", "feature"}, f"待审核产物类型不合法：{body}"
        assert body.get("reviewId"), f"待审核产物缺少 reviewId：{body}"
        return
    message = str(body.get("error") or "")
    assert message, f"一键动作（{kind}）未给出可读的拒绝原因：{body}"
    assert any(key in message for key in KNOWN_REJECTIONS), (
        f"一键动作（{kind}）的拒绝原因不可读：{message}"
    )