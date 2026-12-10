"""压测（性能测试）BDD 步骤：IR 校验 / 任务绑定 / 执行启停与删除 / 秒级序列与结果下载。

契约来源（源仓 backend_web @ main）：
  src/main/java/com/lambdatest/app/controller/PerfScriptController.java
  src/main/java/com/lambdatest/app/perf/ir/IrValidator.java
  src/main/java/com/lambdatest/app/controller/PerformanceTestController.java
  src/main/java/com/lambdatest/app/controller/PerfRunController.java
  src/main/java/com/lambdatest/app/controller/PerfDownloadController.java
  src/main/java/com/lambdatest/app/service/PerfRunService.java
  src/main/java/com/lambdatest/app/perf/engine/RunStateMachine.java
  src/main/java/com/lambdatest/app/ws/PerfRunWebSocketHandler.java（实时帧 /ws/perf/runs/{runId}）

约定：
  * 地址、登录令牌、压测目标地址、项目均来自环境管理（API_BASE_URL / API_TOKEN 或 SATOKEN /
    PERF_TARGET_URL / PERF_PROJECT_ID），不在用例中写死；
  * 每个场景自建脚本与执行记录，可重复执行；执行记录结束即释放后端「全局串行队列」。
"""

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from api.client import ApiClient
from support import env
from utils.env import EnvironmentNotConfigured, api_base_url

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "performance_testing.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

# run 生命周期（RunStateMachine）
TERMINAL_STATUSES = ("finished", "failed", "stopped", "aborted")
ACTIVE_STATUSES = ("pending", "running")

# 保存被拒绝时服务端统一前缀（PerfScriptService#create → IllegalArgumentException）
SAVE_REJECT_PREFIX = "脚本校验失败"


# ==================== 环境与客户端 ====================

def _base_url() -> str:
    """复用测试仓既有约定：API_BASE_URL，缺省回落 UI_BASE_URL + /api。"""
    try:
        return api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))


def _auth_token() -> str:
    token = env.get("API_TOKEN") or env.get("SATOKEN")
    if not token:
        pytest.skip("缺少环境变量 API_TOKEN（Sa-Token 登录态）：请在环境管理里配置具备压测权限的账号令牌")
    return token


def _float_env(name: str, default: float) -> float:
    raw = env.get(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _int_env(name: str, default: int) -> int:
    return int(_float_env(name, float(default)))


def _run_timeout() -> float:
    return _float_env("PERF_RUN_TIMEOUT", 180.0)


def _poll_interval() -> float:
    return _float_env("PERF_POLL_INTERVAL", 1.0)


@pytest.fixture(scope="session")
def api():
    client = ApiClient(base_url=_base_url())
    client.session.headers.update({"satoken": _auth_token(), "Accept": "application/json"})
    return client


@pytest.fixture
def ctx():
    """场景内共享数据（每个场景一份）。"""
    return {}


# ==================== 通用辅助 ====================

def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _resolve_project_id(api) -> int:
    """项目来自环境配置或当前账号可见的项目列表，不硬编码。"""
    configured = env.get("PERF_PROJECT_ID")
    if configured:
        return int(configured)
    for path in ("/test-projects/mine", "/test-projects"):
        resp = api.get(path)
        if resp.status_code != 200:
            continue
        projects = resp.json()
        if isinstance(projects, list) and projects:
            return int(projects[0]["id"])
    pytest.skip("当前账号没有可用项目（或未配置 PERF_PROJECT_ID）：请在环境管理中配置压测项目")


def _target_url(api) -> str:
    """压测目标地址：优先环境配置；缺省打被测服务自身一个只读接口（地址仍来自环境）。"""
    configured = env.get("PERF_TARGET_URL")
    if configured:
        return configured
    return f"{api.base_url}/test-projects/mine"


def _closed_ir(url: str, *, vus: int = 2, duration_seconds=None, iterations=None) -> dict:
    """最小可执行闭环 IR：单个 request 节点 + load（符合 IrValidator 必填要求）。"""
    load = {"mode": "closed", "vus": int(vus)}
    if duration_seconds is not None:
        load["durationSeconds"] = int(duration_seconds)
    if iterations is not None:
        load["iterations"] = int(iterations)
    return {
        "nodes": [
            {"id": "req-1", "type": "request",
             "props": {"method": "GET", "url": url, "protocol": "http"}},
        ],
        "edges": [],
        "load": load,
    }


def _create_script(api, project_id: int, ir: dict, *, name: str | None = None) -> dict:
    payload = {
        "name": name or _unique("qa_perf_script"),
        "description": "BDD 自动化：性能测试脚本",
        "projectId": project_id,
        "irJson": json.dumps(ir, ensure_ascii=False),
    }
    resp = api.post("/perf-scripts", json=payload)
    assert resp.status_code == 201, f"创建压测脚本失败：{resp.status_code} {resp.text[:500]}"
    body = resp.json()
    body["name"] = payload["name"]
    return body


def _start_run(api, script_id: int, task_id: int | None = None) -> dict:
    params = {"scriptId": script_id}
    if task_id is not None:
        params["taskId"] = task_id
    resp = api.post("/perf-runs", params=params)
    assert resp.status_code == 201, f"启动压测执行失败：{resp.status_code} {resp.text[:500]}"
    return resp.json()


def _run_detail(api, run_id: int) -> dict:
    resp = api.get(f"/perf-runs/{run_id}")
    assert resp.status_code == 200, f"查询 run#{run_id} 失败：{resp.status_code} {resp.text[:300]}"
    return resp.json()


def _wait_run(api, run_id: int, predicate, *, timeout: float | None = None, what: str = "") -> dict:
    deadline = time.time() + (timeout or _run_timeout())
    last = {}
    while time.time() < deadline:
        last = _run_detail(api, run_id)
        if predicate(last):
            return last
        time.sleep(_poll_interval())
    raise AssertionError(f"等待 run#{run_id} {what or '进入期望状态'} 超时；最后状态：{last}")


def _wait_series(api, run_id: int, *, step: int = 1, timeout: float | None = None) -> list:
    """轮询秒级序列直到出现数据点（flusher 每秒落一行，空闲窗口不落行）。"""
    deadline = time.time() + (timeout or _float_env("PERF_SERIES_TIMEOUT", 60.0))
    last: list = []
    while time.time() < deadline:
        resp = api.get(f"/perf-runs/{run_id}/series", params={"step": step})
        if resp.status_code == 200:
            last = resp.json() or []
            if last:
                return last
        time.sleep(_poll_interval())
    return last


def _assert_series_row(row: dict) -> None:
    """秒级指标点必须携带与 WS 实时帧同源的核心字段（PerfRunController#seriesMap）。"""
    for key in ("ts", "rps", "activeVus", "totalCount", "p50", "p90", "p95", "p99"):
        assert key in row, f"秒级指标缺少字段 {key}：{row}"


def _parse_instant(value: str | None):
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def _start_long_run(api, ctx) -> None:
    """启动一条长时压测并确认进入 running（全局串行队列：同一时刻只跑一个 run）。"""
    ir = _closed_ir(_target_url(api), vus=1, duration_seconds=_int_env("PERF_LONG_RUN_SECONDS", 60))
    script = _create_script(api, ctx["projectId"], ir)
    ctx["scriptId"] = script["id"]
    run = _start_run(api, script["id"])
    ctx["runId"] = run["id"]
    ctx["run"] = run
    ctx["runningRun"] = _wait_run(
        api, run["id"], lambda r: r["status"] == "running",
        timeout=_int_env("PERF_START_TIMEOUT", 90), what="进入 running 状态",
    )


# ==================== Given ====================

@given("我已登录并选定一个可用于压测的项目")
def _given_project(api, ctx):
    ctx["projectId"] = _resolve_project_id(api)


@given("我准备了一个缺少请求地址且负载并发数非法的 IR")
def _given_invalid_ir(ctx):
    # 结构可解析但语义非法：request 缺 url + 闭环 vus=0（IrValidator 两条独立错误）
    ctx["badIr"] = {
        "nodes": [{"id": "req-1", "type": "request", "props": {"method": "GET", "url": "   "}}],
        "edges": [],
        "load": {"mode": "closed", "vus": 0, "durationSeconds": 5},
    }


@given("我已有一个校验通过的压测脚本")
def _given_valid_script(api, ctx):
    ir = _closed_ir(_target_url(api), vus=2, duration_seconds=10)
    ctx["script"] = _create_script(api, ctx["projectId"], ir)
    ctx["scriptId"] = ctx["script"]["id"]


@given("我已有一个校验通过且目标可达的压测脚本")
def _given_valid_script_reachable(api, ctx):
    ir = _closed_ir(_target_url(api), vus=2, duration_seconds=_int_env("PERF_SHORT_RUN_SECONDS", 6))
    ctx["script"] = _create_script(api, ctx["projectId"], ir)
    ctx["scriptId"] = ctx["script"]["id"]


@given("我已启动一条持续较长时间的压测执行并确认其为 running 状态")
def _given_running_run_for_stop(api, ctx):
    _start_long_run(api, ctx)


@given("我已启动一条持续较长时间的压测执行并确认其处于执行中")
def _given_running_run_for_delete(api, ctx):
    _start_long_run(api, ctx)


@given("我已启动一条会产生秒级指标的压测执行")
def _given_run_for_series(api, ctx):
    ir = _closed_ir(_target_url(api), vus=2, duration_seconds=_int_env("PERF_SERIES_RUN_SECONDS", 8))
    script = _create_script(api, ctx["projectId"], ir)
    ctx["scriptId"] = script["id"]
    run = _start_run(api, script["id"])
    ctx["runId"] = run["id"]


@given("我已跑完一条会产生秒级指标的压测执行")
def _given_finished_run(api, ctx):
    ir = _closed_ir(_target_url(api), vus=2, duration_seconds=_int_env("PERF_REPORT_RUN_SECONDS", 6))
    script = _create_script(api, ctx["projectId"], ir)
    ctx["scriptId"] = script["id"]
    run = _start_run(api, script["id"])
    ctx["runId"] = run["id"]
    ctx["finishedRun"] = _wait_run(
        api, run["id"], lambda r: r["status"] in TERMINAL_STATUSES, what="执行结束",
    )


# ==================== 场景 1：创建与编辑脚本 ====================

@when("我提交一个只含单个 HTTP 请求节点与闭环负载的压测脚本")
def _when_create_script(api, ctx):
    ir = _closed_ir(_target_url(api), vus=1, duration_seconds=5)
    ctx["submittedIr"] = ir
    ctx["script"] = _create_script(api, ctx["projectId"], ir)
    ctx["scriptId"] = ctx["script"]["id"]


@then("脚本创建成功且校验状态为 valid")
def _then_script_valid(api, ctx):
    script = ctx["script"]
    assert script.get("validateStatus") == "valid", f"脚本校验状态期望 valid，实际 {script}"
    detail = api.get(f"/perf-scripts/{ctx['scriptId']}")
    assert detail.status_code == 200, f"查询脚本详情失败：{detail.status_code} {detail.text[:300]}"
    validate = api.post("/perf-scripts/validate", json={"irJson": detail.json()["irJson"]})
    assert validate.status_code == 200, f"保存前校验接口异常：{validate.status_code} {validate.text[:300]}"
    payload = validate.json()
    assert payload.get("valid") is True, f"IR 未通过校验：{payload}"
    assert not payload.get("errors"), f"IR 校验存在错误：{payload.get('errors')}"


@then("脚本详情中的 IR 节点与负载配置可读回")
def _then_ir_round_trip(api, ctx):
    detail = api.get(f"/perf-scripts/{ctx['scriptId']}").json()
    ir = json.loads(detail["irJson"])
    assert [n["id"] for n in ir["nodes"]] == ["req-1"], f"IR 节点未按提交内容回读：{ir.get('nodes')}"
    assert ir["nodes"][0]["type"] == "request"
    assert ir["nodes"][0]["props"]["url"] == ctx["submittedIr"]["nodes"][0]["props"]["url"], "请求地址回读不一致"
    load = ir.get("load") or {}
    assert load.get("mode") == "closed", f"负载模式回读不一致：{load}"
    assert load.get("vus") == 1, f"并发数回读不一致：{load}"


@when("我把该脚本重命名为新的名称并保持 IR 不变")
def _when_rename_script(api, ctx):
    ctx["newName"] = _unique("qa_perf_script_renamed")
    resp = api.put(f"/perf-scripts/{ctx['scriptId']}", json={"name": ctx["newName"]})
    assert resp.status_code == 200, f"重命名脚本失败：{resp.status_code} {resp.text[:300]}"


@then("脚本详情中的名称已更新且 IR 仍然通过校验")
def _then_renamed_ok(api, ctx):
    detail = api.get(f"/perf-scripts/{ctx['scriptId']}").json()
    assert detail.get("name") == ctx["newName"], f"名称未更新：{detail.get('name')}"
    validate = api.post("/perf-scripts/validate", json={"irJson": detail["irJson"]})
    assert validate.status_code == 200, f"校验接口异常：{validate.status_code}"
    assert validate.json().get("valid") is True, f"重命名后 IR 校验失败：{validate.json()}"


# ==================== 场景 2：非法 IR 被拒绝 ====================

@when("我保存该压测脚本")
def _when_save_invalid_script(api, ctx):
    ctx["saveResponse"] = api.post("/perf-scripts", json={
        "name": _unique("qa_perf_bad_script"),
        "projectId": ctx["projectId"],
        "irJson": json.dumps(ctx["badIr"], ensure_ascii=False),
    })


@then("接口返回 400 且错误信息包含「脚本校验失败」")
def _then_save_rejected(ctx):
    resp = ctx["saveResponse"]
    assert resp.status_code == 400, f"非法 IR 期望保存被拒绝（400），实际 {resp.status_code}：{resp.text[:300]}"
    error = (resp.json() or {}).get("error", "")
    assert SAVE_REJECT_PREFIX in error, f"错误信息未提示脚本校验失败：{error!r}"


@then("错误信息指明缺少必填属性与非法并发数")
def _then_reject_reasons(ctx):
    error = (ctx["saveResponse"].json() or {}).get("error", "")
    assert "缺少必填属性: url" in error, f"未指出 request 节点缺少 url：{error!r}"
    assert "闭环负载 vus 必须为正整数" in error, f"未指出闭环并发数非法：{error!r}"


@when("我用同一 IR 调用保存前校验接口")
def _when_validate_invalid_ir(api, ctx):
    ctx["validateResponse"] = api.post(
        "/perf-scripts/validate",
        json={"irJson": json.dumps(ctx["badIr"], ensure_ascii=False)},
    )


@then("校验结果为不合法并列出同样的错误原因")
def _then_validate_lists_errors(ctx):
    resp = ctx["validateResponse"]
    assert resp.status_code == 200, f"校验接口期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    payload = resp.json()
    assert payload.get("valid") is False, f"非法 IR 被判定为合法：{payload}"
    joined = " | ".join(str(e) for e in (payload.get("errors") or []))
    assert "缺少必填属性: url" in joined, f"错误清单缺少 url 必填项：{joined}"
    assert "闭环负载 vus 必须为正整数" in joined, f"错误清单缺少并发数校验：{joined}"


# ==================== 场景 3：任务绑定脚本与执行计划 ====================

@when("我创建一个绑定该脚本并指定并发数与持续时间的性能任务")
def _when_create_task(api, ctx):
    payload = {
        "name": _unique("qa_perf_task"),
        "projectId": ctx["projectId"],
        "scriptId": ctx["scriptId"],
        "testType": "load",
        "concurrency": 2,
        "durationSeconds": 10,
        "description": "BDD 自动化：压测任务",
    }
    resp = api.post("/performance-tests", json=payload)
    assert resp.status_code == 201, f"创建性能任务失败：{resp.status_code} {resp.text[:300]}"
    ctx["task"] = resp.json()
    ctx["taskPayload"] = payload


@then("任务创建成功且状态为 ready")
def _then_task_ready(ctx):
    task = ctx["task"]
    assert task.get("status") == "ready", f"新建任务状态期望 ready，实际 {task.get('status')}"
    assert task.get("scriptId") == ctx["scriptId"], f"任务未绑定压测脚本：{task}"


@then("任务详情返回绑定的脚本与执行计划")
def _then_task_detail(api, ctx):
    resp = api.get(f"/performance-tests/{ctx['task']['id']}")
    assert resp.status_code == 200, f"查询任务详情失败：{resp.status_code} {resp.text[:300]}"
    task = resp.json()
    assert task.get("scriptId") == ctx["scriptId"], f"脚本绑定丢失：{task}"
    assert task.get("concurrency") == ctx["taskPayload"]["concurrency"], f"并发数不一致：{task}"
    assert task.get("durationSeconds") == ctx["taskPayload"]["durationSeconds"], f"持续时间不一致：{task}"


@when("我把该任务的执行计划改为定时执行")
def _when_schedule_task(api, ctx):
    scheduled = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
    ctx["scheduledAt"] = scheduled
    resp = api.put(f"/performance-tests/{ctx['task']['id']}", json={
        "name": ctx["taskPayload"]["name"],
        "scheduledAt": scheduled.strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    assert resp.status_code == 200, f"改为定时执行失败：{resp.status_code} {resp.text[:300]}"
    ctx["task"] = resp.json()


@then("任务状态变为 scheduled 且定时时间与提交一致")
def _then_task_scheduled(ctx):
    task = ctx["task"]
    assert task.get("status") == "scheduled", f"定时任务状态期望 scheduled，实际 {task.get('status')}"
    actual = _parse_instant(task.get("scheduledAt"))
    assert actual == ctx["scheduledAt"], f"定时时间与提交不一致：提交 {ctx['scheduledAt']}，实际 {actual}"


# ==================== 场景 4：启动执行并查看运行状态 ====================

@when("我启动该脚本的压测执行")
def _when_start_run(api, ctx):
    ctx["run"] = _start_run(api, ctx["scriptId"])
    ctx["runId"] = ctx["run"]["id"]


@then("执行记录创建成功且状态处于未终态")
def _then_run_active(ctx):
    run = ctx["run"]
    assert run.get("status") in ACTIVE_STATUSES, f"新建执行状态期望 pending/running，实际 {run.get('status')}"
    assert run.get("scriptId") == ctx["scriptId"], f"执行记录未关联脚本：{run}"


@then("按项目查询执行列表能查到该执行记录")
def _then_run_in_list(api, ctx):
    resp = api.get("/perf-runs", params={"projectId": ctx["projectId"]})
    assert resp.status_code == 200, f"查询执行列表失败：{resp.status_code} {resp.text[:300]}"
    ids = [item.get("id") for item in (resp.json() or [])]
    assert ctx["runId"] in ids, f"执行列表未包含 run#{ctx['runId']}：{ids[:20]}"


@when("我持续查询该执行的运行状态直到结束")
def _when_wait_terminal(api, ctx):
    ctx["finalRun"] = _wait_run(
        api, ctx["runId"], lambda r: r["status"] in TERMINAL_STATUSES, what="进入终态",
    )


@then("执行状态落在终态集合中且结束时间不为空")
def _then_run_terminal(ctx):
    run = ctx["finalRun"]
    assert run.get("status") in TERMINAL_STATUSES, f"执行未进入终态：{run}"
    assert run.get("status") == "finished", (
        f"短时压测执行期望 finished，实际 {run.get('status')}（errorMsg={run.get('errorMsg')}）"
    )
    assert run.get("finishedAt"), f"终态执行缺少结束时间：{run}"


@then("执行汇总包含总请求数与分位数")
def _then_run_summary(ctx):
    run = ctx["finalRun"]
    raw = run.get("summaryJson")
    assert raw, f"执行结束但汇总为空：{run}"
    summary = json.loads(raw)
    for key in ("totalCount", "errorCount", "errorRate", "p50", "p95", "p99"):
        assert key in summary, f"汇总缺少字段 {key}：{sorted(summary)}"
    assert summary["totalCount"] >= 0, f"总请求数非法：{summary['totalCount']}"


# ==================== 场景 5：优雅停止 ====================

@when("我请求优雅停止该压测执行")
def _when_stop_run(api, ctx):
    ctx["stopResponse"] = api.post(f"/perf-runs/{ctx['runId']}/stop")


@then("停止请求返回 200")
def _then_stop_accepted(ctx):
    resp = ctx["stopResponse"]
    assert resp.status_code == 200, f"优雅停止请求失败：{resp.status_code} {resp.text[:300]}"
    assert resp.json().get("id") == ctx["runId"], f"停止返回的执行记录不符：{resp.text[:300]}"


@then("执行最终进入已停止终态且结束时间不为空")
def _then_run_stopped(api, ctx):
    final = _wait_run(api, ctx["runId"], lambda r: r["status"] in TERMINAL_STATUSES, what="停止后进入终态")
    if final.get("status") == "aborted":
        # 全局串行队列下「排队中被取消」是被支持的停止路径（PerfRunService#stop）
        assert "排队中被取消" in (final.get("errorMsg") or ""), f"未按优雅停止收尾：{final}"
    else:
        assert final.get("status") == "stopped", (
            f"期望 stopped，实际 {final.get('status')}（errorMsg={final.get('errorMsg')}）"
        )
    assert final.get("finishedAt"), f"停止后缺少结束时间：{final}"


# ==================== 场景 6：删除执行记录 ====================

@when("我删除这条执行中的压测记录")
def _when_delete_running(api, ctx):
    ctx["deleteActive"] = api.delete(f"/perf-runs/{ctx['runId']}")


@then("接口返回 409 且提示执行中的记录不能删除")
def _then_delete_running_conflict(ctx):
    resp = ctx["deleteActive"]
    assert resp.status_code == 409, f"执行中的记录期望 409，实际 {resp.status_code}：{resp.text[:300]}"
    error = (resp.json() or {}).get("error", "")
    assert "执行中的 run 不能删除" in error, f"提示文案不符：{error!r}"


@when("我停止该执行并等待其进入终态")
def _when_stop_and_wait(api, ctx):
    stop = api.post(f"/perf-runs/{ctx['runId']}/stop")
    assert stop.status_code == 200, f"停止失败：{stop.status_code} {stop.text[:300]}"
    ctx["stoppedRun"] = _wait_run(
        api, ctx["runId"], lambda r: r["status"] in TERMINAL_STATUSES, what="停止后进入终态",
    )


@when("我再次删除这条已结束的压测记录")
def _when_delete_terminal(api, ctx):
    ctx["deleteTerminal"] = api.delete(f"/perf-runs/{ctx['runId']}")


@then("删除成功且再次查询该记录返回 404")
def _then_delete_ok(api, ctx):
    resp = ctx["deleteTerminal"]
    if resp.status_code == 403:
        pytest.skip("当前账号不是该项目管理员（删除执行记录需项目级管理员），跳过删除成功分支")
    assert resp.status_code == 204, f"删除终态记录期望 204，实际 {resp.status_code}：{resp.text[:300]}"
    after = api.get(f"/perf-runs/{ctx['runId']}")
    assert after.status_code == 404, f"删除后仍能查到该执行记录：{after.status_code}"


# ==================== 场景 7：秒级序列与降采样 ====================

@when("我在执行过程中持续查询该执行的秒级指标序列")
def _when_poll_series(api, ctx):
    ctx["seriesDuringRun"] = _wait_series(api, ctx["runId"], step=1)
    ctx["runDuringSeries"] = _run_detail(api, ctx["runId"])


@then("执行期间即可看到非空的秒级指标点且字段完整")
def _then_series_during_run(ctx):
    rows = ctx["seriesDuringRun"]
    assert rows, f"执行期间没有采到秒级指标点（当前状态 {ctx['runDuringSeries'].get('status')}）"
    for row in rows:
        _assert_series_row(row)
        assert row.get("runId") == ctx["runId"], f"序列中混入其他 run 的数据：{row}"


@when("我等到执行结束再以 5 秒时间桶回放同一执行的历史序列")
def _when_replay_history(api, ctx):
    ctx["replayRun"] = _wait_run(
        api, ctx["runId"], lambda r: r["status"] in TERMINAL_STATUSES, what="执行结束",
    )
    full = api.get(f"/perf-runs/{ctx['runId']}/series", params={"step": 1})
    assert full.status_code == 200, f"查询秒级序列失败：{full.status_code} {full.text[:300]}"
    ctx["seriesFull"] = full.json() or []
    downsampled = api.get(f"/perf-runs/{ctx['runId']}/series", params={"step": 5})
    assert downsampled.status_code == 200, f"查询降采样序列失败：{downsampled.status_code} {downsampled.text[:300]}"
    ctx["seriesDownsampled"] = downsampled.json() or []


@then("降采样后的点数不多于秒级点数且仍保留指标字段")
def _then_downsampled(ctx):
    full = ctx["seriesFull"]
    down = ctx["seriesDownsampled"]
    assert full, "执行结束后秒级序列为空，无法验证回放"
    assert len(down) <= len(full), f"降采样点数 {len(down)} 多于秒级点数 {len(full)}"
    for row in down:
        _assert_series_row(row)
    stamps = [row.get("ts") for row in down]
    assert stamps == sorted(stamps), f"回放序列未按时间升序：{stamps[:5]}"
    assert len(set(stamps)) == len(stamps), f"回放序列存在重复时间桶：{stamps[:5]}"


@when("我用非法的 step 与非法的时间游标查询序列")
def _when_invalid_series_queries(api, ctx):
    ctx["badStep"] = api.get(f"/perf-runs/{ctx['runId']}/series", params={"step": 0})
    ctx["badAfter"] = api.get(f"/perf-runs/{ctx['runId']}/series",
                              params={"step": 1, "after": "not-a-timestamp"})


@then("接口返回 400 并提示取值范围与时间格式错误")
def _then_invalid_series_rejected(ctx):
    step_resp = ctx["badStep"]
    assert step_resp.status_code == 400, f"非法 step 期望 400，实际 {step_resp.status_code}：{step_resp.text[:300]}"
    assert "step 取值范围 1-3600 秒" in (step_resp.json() or {}).get("error", ""), \
        f"step 越界提示不符：{step_resp.text[:300]}"
    after_resp = ctx["badAfter"]
    assert after_resp.status_code == 400, f"非法 after 期望 400，实际 {after_resp.status_code}：{after_resp.text[:300]}"
    assert "after 时间格式不正确" in (after_resp.json() or {}).get("error", ""), \
        f"after 格式提示不符：{after_resp.text[:300]}"


# ==================== 场景 8：结果汇总与文件下载 ====================

@when("我查询该执行的压测结果汇总")
def _when_get_report(api, ctx):
    ctx["report"] = api.get(f"/perf-runs/{ctx['runId']}/report")


@then("汇总包含总请求数、错误率与分位数")
def _then_report_summary(ctx):
    resp = ctx["report"]
    assert resp.status_code == 200, f"查询汇总报告失败：{resp.status_code} {resp.text[:300]}"
    report = resp.json()
    for key in ("runId", "status", "totalCount", "errorCount", "errorRate",
                "p50", "p90", "p95", "p99", "p999"):
        assert key in report, f"汇总缺少字段 {key}：{sorted(report)}"
    assert report["runId"] == ctx["runId"], f"汇总的 run 不一致：{report['runId']}"
    assert report.get("durationSeconds") is not None, f"汇总缺少执行时长：{report}"


@then("汇总中携带按秒的序列摘要")
def _then_report_series(ctx):
    report = ctx["report"].json()
    assert "seriesCount" in report, f"汇总缺少 seriesCount：{sorted(report)}"
    assert report["seriesCount"] >= 1, f"汇总的秒级序列点数为 0：{report.get('seriesCount')}"
    assert "peakRps" in report, f"汇总缺少峰值 RPS：{sorted(report)}"
    assert report.get("scriptName"), f"汇总缺少脚本名（脚本上下文）：{report.get('scriptName')}"


@when("我下载该执行的汇总报告与明细结果文件")
def _when_download_files(api, ctx):
    ctx["reportCsv"] = api.get(f"/perf-runs/{ctx['runId']}/report.csv")
    ctx["detailsCsv"] = api.get(f"/perf-runs/{ctx['runId']}/details.csv")


@then("汇总报告以附件形式返回且内容包含压测汇总标题")
def _then_report_csv(ctx):
    resp = ctx["reportCsv"]
    assert resp.status_code == 200, f"下载汇总报告失败：{resp.status_code} {resp.text[:200]}"
    disposition = resp.headers.get("Content-Disposition", "")
    assert "attachment" in disposition, f"汇总报告未以附件返回：{disposition!r}"
    assert f"run-{ctx['runId']}-report.csv" in disposition, f"附件名不符：{disposition!r}"
    text = resp.content.decode("utf-8", errors="replace")
    assert f"# 压测汇总报告 Run #{ctx['runId']}" in text, f"报告缺少标题行：{text[:120]!r}"
    assert "秒级序列: ts,rps,errCount,totalCount,activeVus,p50,p90,p95,p99,p999" in text, \
        f"报告缺少秒级序列表头：{text[:200]!r}"


@then("明细文件返回 CSV 表头或在保留期外返回 410 提示")
def _then_details_csv(ctx):
    resp = ctx["detailsCsv"]
    if resp.status_code == 410:
        body = resp.content.decode("utf-8", errors="replace")
        assert "保留期" in body, f"410 提示未说明明细已过保留期：{body[:200]!r}"
        return
    assert resp.status_code == 200, f"下载明细失败：{resp.status_code} {resp.text[:200]}"
    disposition = resp.headers.get("Content-Disposition", "")
    assert "attachment" in disposition and f"run-{ctx['runId']}-details.csv" in disposition, \
        f"明细未以附件返回：{disposition!r}"
    text = resp.content.decode("utf-8", errors="replace")
    header = "id,ts,workerId,vuId,requestSummary,status,latencyUs,errorType,errorMsg,bytes,sampleRate"
    assert text.startswith(header), f"明细 CSV 表头不符：{text[:200]!r}"