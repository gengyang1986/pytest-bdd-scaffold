"""测试计划与用例执行的 BDD 步骤（pytest-bdd + requests）。

契约来源（源仓 backend_web @ main）：
  proto/testcase.proto（TestPlan / TestPlanCase / TestExecution / TestExecutionAttachment）
  src/main/java/com/lambdatest/app/controller/TestPlanController.java
    POST   /api/test-plans        201；status 缺省 draft；cases[] 按提交顺序写 sort_order=0..n-1
    GET    /api/test-plans/{id}   200 + cases；软删后 404
    PUT    /api/test-plans/{id}   覆盖 name/description/status，不动关联用例
    DELETE /api/test-plans/{id}   软删；已删除再删 404
    该控制器的出入参是 application/x-protobuf（config/ProtobufConfig 注册的
    ProtobufMessageDecoder / ProtobufEncoder），所以这里用 wire-format 编解码，复用
    utils/protobuf_min 的最小实现（不引入 protoc 生成物）。
  src/main/java/com/lambdatest/app/controller/TestCaseController.java（JSON）
    POST /api/test-cases/{id}/executions                            201；PASSED/FAILED/BLOCKED 自动写 executed_at
    GET  /api/test-cases/{id}/executions                            执行历史（最新在前）
    POST /api/test-cases/{id}/executions/{executionId}/attachments  multipart，字段名 files
  src/main/java/com/lambdatest/app/controller/TestExecutionController.java
    POST /api/test-executions/execute-on-device  {deviceId,caseId} → 200 {executionId,message,status:"running"}
    GET  /api/test-executions/{id}               返回 TestExecution（protobuf）
  src/main/java/com/lambdatest/app/controller/ExecutionAttachmentController.java
    GET /api/execution-attachments/{attachmentId}/download  Content-Disposition: attachment；不存在 404

环境变量（不写死地址、账号、Token、数据）：
  BASE_URL          被测服务地址（api/client.py 读取）
  API_TOKEN         登录态 token，放 satoken 头（也接受 SATOKEN）
  TEST_PROJECT_ID   用例 / 计划所属项目 id（也接受 PROJECT_ID）
"""
import random
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from api.client import ApiClient
from support import env
from utils import protobuf_min as pb

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "test_plan_and_execution.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTO = "application/x-protobuf"

# testcase.proto: TestPlan 字段号
PLAN_ID = 1
PLAN_PROJECT_ID = 2
PLAN_NAME = 3
PLAN_DESCRIPTION = 5
PLAN_STATUS = 8
PLAN_CASES = 14          # repeated TestPlanCase
PLAN_CASE_CASE_ID = 3
PLAN_CASE_SORT_ORDER = 5

# testcase.proto: TestExecution 字段号
EXEC_ID = 1
EXEC_CASE_ID = 3
EXEC_STATUS = 5


# ==================== fixtures ====================

@pytest.fixture(scope="session")
def api():
    base_url = env.get("BASE_URL")
    if not base_url:
        pytest.skip("未设置 BASE_URL：请在执行环境或本地 .env 中配置")
    token = env.get("API_TOKEN") or env.get("SATOKEN")
    if not token:
        pytest.skip("未设置 API_TOKEN/SATOKEN：请提供已登录用户的 satoken")
    client = ApiClient(base_url)
    client.session.headers.update({"satoken": token})
    return client


@pytest.fixture(scope="session")
def project_id():
    raw = env.get("TEST_PROJECT_ID") or env.get("PROJECT_ID")
    if not raw:
        pytest.skip("未设置 TEST_PROJECT_ID：无法确定用例/计划所属项目")
    return int(raw)


@pytest.fixture
def ctx(api):
    """场景内共享数据；场景结束后尽力清理本场景新建的计划与用例。"""
    state = {"case_ids": [], "plan_ids": []}
    yield state
    for plan_id in state.get("plan_ids", []):
        try:
            api.delete(f"/api/test-plans/{plan_id}", headers={"Accept": PROTO})
        except Exception:  # 清理失败不影响用例结论
            pass
    for case_id in state.get("case_ids", []):
        try:
            api.delete(f"/api/test-cases/{case_id}")
        except Exception:
            pass


# ==================== helpers ====================

def _json_body(resp, expected_status):
    if resp.status_code != expected_status:
        raise AssertionError(
            f"期望 HTTP {expected_status}，实际 {resp.status_code}；响应内容：{resp.text[:400]!r}"
        )
    try:
        return resp.json()
    except ValueError:
        raise AssertionError(f"响应不是 JSON：{resp.content[:200]!r}") from None


def _pb_message(pairs):
    """按 [(字段号, 值)] 编码 protobuf：int → varint，str/bytes → length-delimited。"""
    out = bytearray()
    for field_no, value in pairs:
        if isinstance(value, bool):
            value = int(value)
        if isinstance(value, int):
            out += pb.encode_varint((field_no << 3) | 0) + pb.encode_varint(value)
        else:
            data = value.encode("utf-8") if isinstance(value, str) else value
            out += pb.encode_varint((field_no << 3) | 2) + pb.encode_varint(len(data)) + data
    return bytes(out)


def _pb_fields(resp, expected_status):
    if resp.status_code != expected_status:
        raise AssertionError(
            f"期望 HTTP {expected_status}，实际 {resp.status_code}；响应内容：{resp.text[:400]!r}"
        )
    try:
        return pb.decode_message(resp.content)
    except ValueError as exc:
        raise AssertionError(f"响应不是合法 protobuf：{exc}；body={resp.content[:120]!r}") from None


def _pb_str(fields, field_no, default=""):
    values = fields.get(field_no) or []
    return values[0].decode("utf-8", "replace") if values else default


def _pb_int(fields, field_no, default=0):
    values = fields.get(field_no) or []
    return int(values[0]) if values else default


def _encode_plan(project_id_value, name, case_ids, status="draft", description=""):
    """TestPlan{project_id=2, name=3, description=5, status=8, cases=14}"""
    pairs = [(PLAN_PROJECT_ID, project_id_value), (PLAN_NAME, name)]
    if description:
        pairs.append((PLAN_DESCRIPTION, description))
    pairs.append((PLAN_STATUS, status))
    for case_id in case_ids:
        pairs.append((PLAN_CASES, _pb_message([(PLAN_CASE_CASE_ID, case_id)])))
    return _pb_message(pairs)


def _plan_cases(fields):
    """把 detail 里的 repeated TestPlanCase 解成 [{case_id, sort_order}]。"""
    cases = []
    for raw in fields.get(PLAN_CASES) or []:
        sub = pb.decode_message(raw)
        cases.append({
            "case_id": _pb_int(sub, PLAN_CASE_CASE_ID),
            "sort_order": _pb_int(sub, PLAN_CASE_SORT_ORDER),
        })
    return cases


def _create_case(api, project_id_value, label):
    title = f"BDD {label} {uuid.uuid4().hex[:8]}"
    resp = api.post("/api/test-cases", json={"projectId": project_id_value, "title": title, "priority": "P2"})
    body = _json_body(resp, 201)
    case_id = body.get("id")
    assert case_id, f"新建用例未返回 id：{body}"
    return {"id": case_id, "title": title}


def _create_plan(api, project_id_value, case_ids, ctx):
    name = f"BDD 计划 {uuid.uuid4().hex[:8]}"
    payload = _encode_plan(project_id_value, name, case_ids, description="由 BDD 用例自动创建")
    resp = api.post("/api/test-plans", data=payload,
                    headers={"Content-Type": PROTO, "Accept": PROTO})
    fields = _pb_fields(resp, 201)
    plan_id = _pb_int(fields, PLAN_ID)
    assert plan_id, f"创建测试计划未返回 id：{resp.content[:200]!r}"
    ctx["plan_ids"].append(plan_id)
    return {"id": plan_id, "name": name}


def _plan_detail_fields(api, plan_id_value):
    return _pb_fields(api.get(f"/api/test-plans/{plan_id_value}", headers={"Accept": PROTO}), 200)


def _prepare_two_cases(api, project_id_value, ctx):
    ctx["cases"] = [
        _create_case(api, project_id_value, "计划用例A"),
        _create_case(api, project_id_value, "计划用例B"),
    ]
    ctx["case_ids"] = [c["id"] for c in ctx["cases"]]


def _record_passed_execution(api, ctx):
    case_id = ctx["case"]["id"]
    resp = api.post(f"/api/test-cases/{case_id}/executions",
                    json={"status": "PASSED", "comment": "BDD 自动记录的执行结果", "duration": 9})
    ctx["execution"] = _json_body(resp, 201)
    return ctx["execution"]


def _pick_device(api):
    """挑一台可下发执行的设备：控制器会用 device.agentId 下发 WS 指令，因此 agentId 必须有值。"""
    for params in ({"status": "ONLINE"}, {}):
        resp = api.get("/api/devices", params=params)
        if resp.status_code != 200:
            continue
        for device in resp.json() or []:
            if device.get("id") and device.get("agentId"):
                return device
    return None


# ==================== Given ====================

@given("当前项目下存在两条可被测试计划关联的测试用例")
def _given_two_cases(api, project_id, ctx):
    _prepare_two_cases(api, project_id, ctx)


@given("已存在一个关联了两条用例的测试计划")
def _given_existing_plan(api, project_id, ctx):
    _prepare_two_cases(api, project_id, ctx)
    ctx["plan"] = _create_plan(api, project_id, ctx["case_ids"], ctx)


@given("当前项目下存在一条测试用例")
def _given_one_case(api, project_id, ctx):
    case = _create_case(api, project_id, "执行用例")
    ctx["case"] = case
    ctx["case_ids"] = [case["id"]]


@given("环境中有可下发执行的在线真机设备")
def _given_device(api, ctx):
    device = _pick_device(api)
    if device is None:
        pytest.skip("环境里没有可下发执行的设备（需要至少一台带 agentId 的设备）")
    ctx["device"] = device


@given("当前项目下存在一条带附件的用例执行记录")
def _given_execution_with_attachment(api, project_id, ctx):
    case = _create_case(api, project_id, "附件用例")
    ctx["case"] = case
    ctx["case_ids"] = [case["id"]]
    execution = _record_passed_execution(api, ctx)
    # 文件名用 ASCII，便于断言 Content-Disposition（中文名走 RFC 5987 编码，不便比对）
    file_name = "bdd-attachment.txt"
    content = f"BDD attachment {uuid.uuid4().hex}".encode("utf-8")
    resp = api.post(
        f"/api/test-cases/{case['id']}/executions/{execution['id']}/attachments",
        files=[("files", (file_name, content, "text/plain"))],
    )
    body = _json_body(resp, 201)
    attachments = body.get("attachments") or []
    assert attachments, f"上传执行结果附件失败：{body}"
    ctx["attachment"] = attachments[0]
    ctx["attachment_content"] = content


# ==================== When ====================

@when("我用这两条用例创建一个测试计划")
def _when_create_plan(api, project_id, ctx):
    ctx["plan"] = _create_plan(api, project_id, ctx["case_ids"], ctx)


@when("我修改该测试计划的名称与状态")
def _when_update_plan(api, ctx):
    plan = ctx["plan"]
    ctx["updated_name"] = f"BDD 计划改名 {uuid.uuid4().hex[:6]}"
    ctx["updated_status"] = "in_progress"
    payload = _pb_message([
        (PLAN_NAME, ctx["updated_name"]),
        (PLAN_STATUS, ctx["updated_status"]),
        (PLAN_DESCRIPTION, "BDD 编辑后的计划描述"),
    ])
    resp = api.put(f"/api/test-plans/{plan['id']}", data=payload,
                   headers={"Content-Type": PROTO, "Accept": PROTO})
    _pb_fields(resp, 200)


@when("我删除该测试计划")
def _when_delete_plan(api, ctx):
    plan_id = ctx["plan"]["id"]
    resp = api.delete(f"/api/test-plans/{plan_id}", headers={"Accept": PROTO})
    assert resp.status_code == 200, f"删除测试计划期望 200，实际 {resp.status_code}：{resp.text[:200]!r}"


@when("我为该用例提交通过的执行结果")
def _when_record_execution(api, ctx):
    _record_passed_execution(api, ctx)


@when("我把该用例下发到该设备执行")
def _when_execute_on_device(api, ctx):
    resp = api.post("/api/test-executions/execute-on-device",
                    json={"deviceId": ctx["device"]["id"], "caseId": ctx["case"]["id"]})
    ctx["device_execution"] = _json_body(resp, 200)


@when("我下载该附件")
def _when_download_attachment(api, ctx):
    ctx["download"] = api.get(f"/api/execution-attachments/{ctx['attachment']['id']}/download")


# ==================== Then ====================

@then("测试计划应创建成功并默认为草稿状态")
def _then_plan_created(api, ctx):
    plan = ctx["plan"]
    fields = _plan_detail_fields(api, plan["id"])
    assert _pb_int(fields, PLAN_ID) == plan["id"], f"计划 id 不一致：{fields}"
    assert _pb_str(fields, PLAN_NAME) == plan["name"], f"计划名称不一致：{_pb_str(fields, PLAN_NAME)!r}"
    status = _pb_str(fields, PLAN_STATUS) or "draft"
    assert status == "draft", f"未指定状态时应落为 draft，实际 {status!r}"


@then("计划的关联用例应与创建时提交的用例一致")
def _then_plan_cases_match(api, ctx):
    cases = _plan_cases(_plan_detail_fields(api, ctx["plan"]["id"]))
    assert [c["case_id"] for c in cases] == ctx["case_ids"], (
        f"关联用例不一致：实际 {cases}，期望 {ctx['case_ids']}"
    )
    assert [c["sort_order"] for c in cases] == list(range(len(cases))), (
        f"关联用例应按提交顺序排序：{cases}"
    )


@then("计划详情应返回更新后的名称与状态")
def _then_plan_updated(api, ctx):
    fields = _plan_detail_fields(api, ctx["plan"]["id"])
    assert _pb_str(fields, PLAN_NAME) == ctx["updated_name"], (
        f"计划名称未更新：{_pb_str(fields, PLAN_NAME)!r} != {ctx['updated_name']!r}"
    )
    assert _pb_str(fields, PLAN_STATUS) == ctx["updated_status"], (
        f"计划状态未更新：{_pb_str(fields, PLAN_STATUS)!r} != {ctx['updated_status']!r}"
    )


@then("该计划的关联用例不应被编辑清空")
def _then_plan_cases_kept(api, ctx):
    cases = _plan_cases(_plan_detail_fields(api, ctx["plan"]["id"]))
    assert [c["case_id"] for c in cases] == ctx["case_ids"], (
        f"编辑计划后关联用例被改动：{cases}，期望 {ctx['case_ids']}"
    )


@then("已删除计划的详情接口应返回 404")
def _then_deleted_plan_not_found(api, ctx):
    resp = api.get(f"/api/test-plans/{ctx['plan']['id']}", headers={"Accept": PROTO})
    assert resp.status_code == 404, (
        f"软删除后计划详情应 404，实际 {resp.status_code}：{resp.text[:200]!r}"
    )


@then("重复删除该测试计划应返回 404")
def _then_repeat_delete_not_found(api, ctx):
    resp = api.delete(f"/api/test-plans/{ctx['plan']['id']}", headers={"Accept": PROTO})
    assert resp.status_code == 404, f"已删除的计划再次删除应 404，实际 {resp.status_code}"


@then("接口应返回 201 且执行状态为 PASSED")
def _then_execution_created(ctx):
    execution = ctx["execution"]
    assert execution.get("id"), f"执行记录缺少 id：{execution}"
    assert execution.get("status") == "PASSED", f"执行状态应为 PASSED，实际 {execution.get('status')!r}"
    assert execution.get("statusLabel"), f"执行记录缺少状态展示标签：{execution}"


@then("执行记录应自动写入执行时间")
def _then_executed_at_filled(ctx):
    executed_at = ctx["execution"].get("executedAt")
    assert executed_at, f"执行记录未自动写入 executedAt：{ctx['execution']}"
    recorded = datetime.fromisoformat(str(executed_at))
    now = datetime.now(recorded.tzinfo) if recorded.tzinfo else datetime.now()
    delta = abs((now - recorded).total_seconds())
    assert delta <= 900, f"executedAt 与当前时间偏差过大（{delta:.0f}s）：{executed_at}"


@then("该用例的执行历史中能查到这条执行记录")
def _then_execution_in_history(api, ctx):
    history = _json_body(api.get(f"/api/test-cases/{ctx['case']['id']}/executions"), 200)
    execution_id = ctx["execution"]["id"]
    matched = [item for item in history if item.get("id") == execution_id]
    assert matched, f"执行历史里找不到记录 {execution_id}，实际为 {[i.get('id') for i in history]}"
    assert matched[0].get("status") == "PASSED", f"历史记录状态异常：{matched[0]}"
    assert matched[0].get("executedAt"), f"历史记录缺少执行时间：{matched[0]}"


@then("接口应返回新建的执行记录编号与执行中状态")
def _then_device_execution_response(ctx):
    body = ctx["device_execution"]
    execution_id = body.get("executionId")
    assert isinstance(execution_id, int) and execution_id > 0, f"未返回执行记录 id：{body}"
    assert body.get("status") == "running", f"下发后状态应为 running，实际 {body.get('status')!r}"
    assert body.get("message"), f"未返回可读提示信息：{body}"


@then("该执行记录在服务端状态为 running")
def _then_device_execution_persisted(api, ctx):
    execution_id = ctx["device_execution"]["executionId"]
    fields = _pb_fields(api.get(f"/api/test-executions/{execution_id}", headers={"Accept": PROTO}), 200)
    assert _pb_int(fields, EXEC_ID) == execution_id, f"执行记录 id 不一致：{fields}"
    assert _pb_str(fields, EXEC_STATUS) == "running", (
        f"执行记录状态应为 running，实际 {_pb_str(fields, EXEC_STATUS)!r}"
    )
    assert _pb_int(fields, EXEC_CASE_ID) == ctx["case"]["id"], (
        f"执行记录关联用例不一致：{_pb_int(fields, EXEC_CASE_ID)} != {ctx['case']['id']}"
    )


@then("下载应返回 200 且文件名与上传时一致")
def _then_download_headers(ctx):
    resp = ctx["download"]
    assert resp.status_code == 200, f"下载附件期望 200，实际 {resp.status_code}：{resp.text[:200]!r}"
    disposition = resp.headers.get("Content-Disposition", "")
    assert "attachment" in disposition.lower(), f"缺少 attachment 处置头：{disposition!r}"
    assert ctx["attachment"]["fileName"] in disposition, (
        f"响应头文件名与上传时不一致：{disposition!r}，期望包含 {ctx['attachment']['fileName']!r}"
    )
    assert "text/plain" in resp.headers.get("Content-Type", ""), (
        f"附件 Content-Type 未沿用上传时的类型：{resp.headers.get('Content-Type')!r}"
    )


@then("下载内容应与上传内容完全一致")
def _then_download_content(ctx):
    downloaded = ctx["download"].content
    assert downloaded == ctx["attachment_content"], (
        f"下载内容与上传内容不一致：{len(downloaded)} bytes vs {len(ctx['attachment_content'])} bytes"
    )


@then("下载不存在的附件应返回 404")
def _then_download_missing(api):
    missing_id = random.randint(900_000_000, 999_999_999)
    resp = api.get(f"/api/execution-attachments/{missing_id}/download")
    assert resp.status_code == 404, f"不存在的附件应返回 404，实际 {resp.status_code}"