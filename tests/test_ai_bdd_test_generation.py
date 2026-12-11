"""AI 生成 BDD 测试（ai-bdd-test-generation）的 BDD 步骤。

契约来源（源仓 backend_web @ main）：
  src/main/java/com/lambdatest/app/controller/BddTestController.java
  src/main/java/com/lambdatest/app/bdd/BddTestGenerationService.java
  src/main/java/com/lambdatest/app/bdd/BddFrameworkProfile.java
  src/main/java/com/lambdatest/app/bdd/BddStalenessService.java
  src/main/java/com/lambdatest/app/bdd/BddScaffoldService.java
  src/main/java/com/lambdatest/app/bdd/BddRunService.java
  src/main/java/com/lambdatest/app/bdd/TestRepoCaseSyncService.java

约定（与测试仓模板一致）：
  - 地址、令牌、项目/供应商/模型/源仓 id 全部来自环境变量，代码里不写 baseUrl、账号、Token；
  - HTTP 调用统一走 api/client.py 的 ApiClient；
  - 生成会真实调用大模型：同一项目在同一进程内只生成一次，跨场景复用结果。
"""
from __future__ import annotations

import pytest
import requests
from pytest_bdd import given, scenarios, then, when

from api.client import ApiClient
from support.env import get

scenarios("../features/ai_bdd_test_generation.feature")

PENDING = "pending"
ALLOW_CODE_READ_HINT = "允许读取代码"

# 产物布局（BddFrameworkProfile.featurePath / stepsPathForContent）
LAYOUT = {
    "pytest-bdd": ("features/", ".feature", "tests/test_", ".py"),
    "playwright-bdd": ("features/", ".feature", "steps/", ".steps.js"),
    "cucumber-jvm": ("src/test/resources/features/", ".feature", "src/test/java/", ".java"),
}


# ---------------------------------------------------------------- 环境与 fixtures

def _int_env(name: str, hint: str) -> int:
    raw = get(name)
    if not raw:
        pytest.skip(f"缺少环境变量 {name}：{hint}")
    try:
        return int(str(raw).strip())
    except ValueError:
        pytest.skip(f"环境变量 {name}={raw!r} 不是整数")


def _optional_int_env(name: str):
    raw = get(name)
    if not raw:
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        pytest.skip(f"环境变量 {name}={raw!r} 不是整数")


def _api_base_url() -> str:
    base = get("API_BASE_URL")
    if base:
        base = base.rstrip("/")
        return base if base.endswith("/api") else f"{base}/api"
    ui = get("UI_BASE_URL") or get("BASE_URL")
    if ui:
        return f"{ui.rstrip('/')}/api"
    pytest.skip("缺少环境变量 API_BASE_URL（或 UI_BASE_URL/BASE_URL）：请在「环境管理」配置后端地址")


@pytest.fixture(scope="session")
def api() -> ApiClient:
    token = get("API_TOKEN") or get("SATOKEN")
    if not token:
        pytest.skip("缺少环境变量 API_TOKEN：请在「环境管理」配置一个项目成员的访问令牌")
    session = requests.Session()
    session.headers.update({
        "satoken": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    return ApiClient(base_url=_api_base_url(), session=session)


@pytest.fixture(scope="session")
def project_id() -> int:
    return _int_env("BDD_PROJECT_ID", "执行 BDD 测试生成的项目 id")


@pytest.fixture
def ctx() -> dict:
    """场景内共享数据（每个场景一份）。"""
    return {}


# ---------------------------------------------------------------- 被测接口的最小客户端

class BddTestApi:
    """/api/projects/{projectId}/bdd-tests 的最小客户端。"""

    def __init__(self, api: ApiClient, project_id: int):
        self._api = api
        self.project_id = project_id
        self._base = f"/projects/{project_id}/bdd-tests"

    def _call(self, method: str, suffix: str = "", **kwargs):
        resp = self._api.request(method, f"{self._base}{suffix}", **kwargs)
        body = None
        if resp.content:
            try:
                body = resp.json()
            except ValueError:
                body = {"raw": resp.text}
        return resp.status_code, body

    def generate(self, payload: dict):
        return self._call("POST", "/generate", json=payload)

    def update(self, artifact_id: int, payload: dict):
        return self._call("POST", f"/{artifact_id}/update", json=payload)

    def test_code(self):
        return self._call("GET", "/test-code")

    def test_code_detail(self, artifact_id: int):
        return self._call("GET", f"/test-code/{artifact_id}")

    def evidence(self, artifact_id: int):
        return self._call("GET", f"/test-code/{artifact_id}/evidence")

    def artifacts(self):
        return self._call("GET", "/artifacts")

    def impact(self, artifact_id: int):
        return self._call("GET", f"/artifacts/{artifact_id}/impact")

    def scaffold(self):
        return self._call("POST", "/scaffold")

    def run(self):
        return self._call("POST", "/run")

    def runs(self):
        return self._call("GET", "/runs")

    def features(self, ref: str | None = None):
        suffix = "/features" if not ref else f"/features?ref={ref}"
        return self._call("GET", suffix)

    def sync_cases(self):
        return self._call("POST", "/sync-cases")


# ---------------------------------------------------------------- 生成（同一进程内只调一次模型）

_GENERATE_CACHE: dict[str, tuple[int, dict | None]] = {}


def _generation_payload(provider_id: int, model_id: str) -> dict:
    payload: dict = {"providerId": provider_id, "modelId": model_id}
    source_repo_id = _optional_int_env("BDD_SOURCE_REPO_ID")
    if source_repo_id is not None:
        payload["sourceRepoId"] = source_repo_id
    source_ref = get("BDD_SOURCE_REF")
    if source_ref:
        payload["sourceRef"] = source_ref
    version = get("BDD_VERSION")
    if version:
        payload["version"] = version
    return payload


def _generate_once(client: BddTestApi, provider_id: int, model_id: str) -> tuple[int, dict | None]:
    key = f"{client.project_id}|{provider_id}|{model_id}"
    if key not in _GENERATE_CACHE:
        _GENERATE_CACHE[key] = client.generate(_generation_payload(provider_id, model_id))
    return _GENERATE_CACHE[key]


def _allow_read_provider_id(ctx: dict) -> int:
    return ctx.get("provider_id") or _int_env(
        "BDD_PROVIDER_ID", "已启用且开启「允许读取代码」的供应商 id")


def _model_id(ctx: dict) -> str:
    model_id = ctx.get("model_id") or get("BDD_MODEL_ID")
    if not model_id:
        pytest.skip("缺少环境变量 BDD_MODEL_ID：该供应商下用于生成的模型 id")
    return model_id


def _pending_artifact_ids(client: BddTestApi) -> set:
    status, body = client.test_code()
    assert status == 200, f"AI 测试代码列表应可读：status={status}, body={body}"
    return {
        item.get("id")
        for item in (body or {}).get("items") or []
        if item.get("status") == PENDING
    }


def _ensure_artifact(api: ApiClient, project_id: int, ctx: dict) -> int:
    """环境变量指定的产物优先；否则复用本次生成的第一条产物。"""
    client = ctx.get("client") or BddTestApi(api, project_id)
    ctx["client"] = client
    env_id = _optional_int_env("BDD_ARTIFACT_ID")
    if env_id is not None:
        return env_id
    status, body = _generate_once(client, _allow_read_provider_id(ctx), _model_id(ctx))
    items = (body or {}).get("items") or []
    assert status == 200 and items, (
        f"需要一条已生成的 BDD feature 产物：status={status}, body={body}"
    )
    return items[0]["id"]


# ---------------------------------------------------------------- 场景 1 / 2

@given("项目已配置源仓与 pytest-bdd 测试仓并启用了允许读取代码的供应商")
def _given_ready_project(api, project_id, ctx):
    client = BddTestApi(api, project_id)
    status, body = client.features()
    assert status == 200, (
        f"项目应已配置可读的测试代码仓（GET /features 返回 {status}，body={body}）；"
        "缺失时请先在项目详情添加仓库角色=测试代码仓"
    )
    ctx["client"] = client
    ctx["provider_id"] = _allow_read_provider_id(ctx)
    ctx["model_id"] = _model_id(ctx)


@when("我在项目页以该供应商的模型发起生成 BDD 测试")
def _when_generate(api, project_id, ctx):
    client = ctx.get("client") or BddTestApi(api, project_id)
    ctx["client"] = client
    ctx["generate_status"], ctx["generate_body"] = _generate_once(
        client, _allow_read_provider_id(ctx), _model_id(ctx))


@then("接口返回 200 且至少落成一条待审核产物")
def _then_generated_pending(ctx):
    status, body = ctx["generate_status"], ctx["generate_body"] or {}
    assert status == 200, f"生成应成功：status={status}, body={body}"
    items = body.get("items") or []
    assert items, f"生成应至少落成一条待审核产物：{body}"
    for item in items:
        assert item.get("id"), f"产物应带 id：{item}"
        assert item.get("status") == PENDING, f"新生成产物必须为待审核（pending）：{item}"
    # 兼容旧调用方：顶层同时回传首个 feature 的字段
    assert body.get("id") == items[0]["id"], f"顶层应兼容回传首个 feature 字段：{body}"
    ctx["generated_items"] = items


@then("每条产物的 feature 与 step 路径符合 pytest-bdd 布局")
def _then_paths_follow_framework(ctx):
    for item in ctx["generated_items"]:
        framework = str(item.get("framework") or "").strip().lower()
        layout = LAYOUT.get(framework)
        assert layout, f"测试仓框架应为 playwright-bdd/cucumber-jvm/pytest-bdd 之一：{item}"
        feature_prefix, feature_suffix, steps_prefix, steps_suffix = layout
        feature_path = item.get("featurePath") or ""
        steps_path = item.get("stepsPath") or ""
        assert feature_path.startswith(feature_prefix) and feature_path.endswith(feature_suffix), (
            f"{framework} 的 feature 路径应落在 {feature_prefix}*{feature_suffix}：{feature_path}"
        )
        assert steps_path.startswith(steps_prefix) and steps_path.endswith(steps_suffix), (
            f"{framework} 的 step 路径应落在 {steps_prefix}*{steps_suffix}：{steps_path}"
        )
        assert feature_path and steps_path and feature_path != steps_path


@then("产物记录源仓来源信息与读取过的源文件清单")
def _then_provenance(ctx):
    client = ctx["client"]
    status, body = client.artifacts()
    assert status == 200, f"产物陈旧/影响面列表应可读：status={status}, body={body}"
    rows = {row.get("id"): row for row in (body or {}).get("items") or []}
    for item in ctx["generated_items"]:
        row = rows.get(item["id"])
        assert row, f"刚生成的产物 {item['id']} 应出现在 /artifacts（含 provenance）列表"
        assert row.get("sourceRepoId"), f"产物应记录源仓 id（生成时用于 SHA 盖章）：{row}"
        assert isinstance(row.get("sourceFiles"), list), f"sourceFiles 应为文件清单：{row}"
        assert row.get("sourceFiles"), (
            f"生成期应收集到读取过的源文件（SourceFileCollector / 索引概览预注入）：{row}"
        )


@then("该产物出现在 AI 测试代码只读列表的摘要里")
def _then_listed_in_test_code_view(ctx):
    status, body = ctx["client"].test_code()
    assert status == 200, f"AI 测试代码列表应可读：status={status}, body={body}"
    items = (body or {}).get("items") or []
    ids = {item.get("id") for item in items}
    for item in ctx["generated_items"]:
        assert item["id"] in ids, f"待审核产物 {item['id']} 应出现在 AI 测试代码列表（含待审核）"
    ctx["test_code_items"] = items


@then("返回的 items 数量不少于 2 且与 count 一致")
def _then_batch_has_multiple(ctx):
    body = ctx["generate_body"] or {}
    items = body.get("items") or []
    if len(items) < 2:
        pytest.skip(
            f"本次模型只输出了 {len(items)} 个 feature：多 feature 落库需用含多个业务功能的源仓重试"
        )
    assert body.get("count") == len(items), f"count 应与 items 数量一致：{body}"


@then("每条产物都是待审核状态且 feature 路径互不重复")
def _then_batch_each_pending_distinct(ctx):
    items = (ctx["generate_body"] or {}).get("items") or []
    ids = [item.get("id") for item in items]
    assert len(set(ids)) == len(ids), f"同一次生成应分别落成不同产物：{ids}"
    for item in items:
        assert item.get("status") == PENDING, f"同批产物都应为待审核：{item}"
    feature_paths = [item.get("featurePath") for item in items]
    steps_paths = [item.get("stepsPath") for item in items]
    assert len(set(feature_paths)) == len(feature_paths), f"feature 路径应互不重复：{feature_paths}"
    assert len(set(steps_paths)) == len(steps_paths), f"step 路径应互不重复：{steps_paths}"


@then("每条产物都能在 AI 测试代码列表里按 id 找到")
def _then_batch_all_listed(ctx):
    status, body = ctx["client"].test_code()
    assert status == 200, f"AI 测试代码列表应可读：status={status}, body={body}"
    ids = {item.get("id") for item in (body or {}).get("items") or []}
    for item in (ctx["generate_body"] or {}).get("items") or []:
        assert item["id"] in ids, f"产物 {item['id']} 应出现在 AI 测试代码列表"


# ---------------------------------------------------------------- 场景 3

@given("项目已配置测试仓并存在一个未开启允许读取代码的供应商")
def _given_provider_without_code_read(api, project_id, ctx):
    client = BddTestApi(api, project_id)
    status, body = client.features()
    assert status == 200, f"项目应已配置测试代码仓：status={status}, body={body}"
    ctx["client"] = client
    ctx["no_read_provider_id"] = _int_env(
        "BDD_NO_CODE_READ_PROVIDER_ID", "未开启「允许读取代码」的供应商 id（模型设置页可切换）")
    ctx["model_id"] = _model_id(ctx)
    ctx["pending_before"] = _pending_artifact_ids(client)


@when("我用该供应商的模型发起生成 BDD 测试")
def _when_generate_with_forbidden_provider(ctx):
    ctx["reject_status"], ctx["reject_body"] = ctx["client"].generate(
        _generation_payload(ctx["no_read_provider_id"], ctx["model_id"]))


@then("接口返回 422 且错误信息提示开启允许读取代码")
def _then_rejected_422(ctx):
    status, body = ctx["reject_status"], ctx["reject_body"] or {}
    assert status == 422, f"未开启「允许读取代码」时必须拒绝生成（422）：status={status}, body={body}"
    error = str(body.get("error") or "")
    assert ALLOW_CODE_READ_HINT in error, f"错误信息应提示开启「允许读取代码」：{body}"
    assert not body.get("items"), f"拒绝时不应返回任何产物：{body}"


@then("待审核产物数量没有增加")
def _then_no_new_artifact(ctx):
    after = _pending_artifact_ids(ctx["client"])
    before = ctx["pending_before"]
    assert after == before, f"拒绝生成不应落库：before={sorted(before)}, after={sorted(after)}"


# ---------------------------------------------------------------- 场景 4

@given("本项目已存在一条 AI 生成的 BDD feature 产物")
def _given_existing_artifact(api, project_id, ctx):
    client = ctx.get("client") or BddTestApi(api, project_id)
    ctx["client"] = client
    artifact_id = _ensure_artifact(api, project_id, ctx)
    status, detail = client.test_code_detail(artifact_id)
    assert status == 200, f"AI 测试代码详情应可读：id={artifact_id}, status={status}, body={detail}"
    ctx["artifact_id"] = artifact_id
    ctx["original_detail"] = detail


@when("我读取 AI 测试代码只读列表")
def _when_read_test_code_list(ctx):
    ctx["list_status"], ctx["list_body"] = ctx["client"].test_code()


@then("列表项包含标题、状态、框架与文件路径但不含 feature 正文")
def _then_list_is_summary(ctx):
    status, body = ctx["list_status"], ctx["list_body"] or {}
    assert status == 200, f"AI 测试代码列表应可读：status={status}, body={body}"
    items = body.get("items") or []
    assert items, "AI 测试代码列表应包含待审核/已通过/已推送的 feature 产物"
    for item in items:
        for key in ("id", "title", "version", "status", "framework",
                    "featurePath", "stepsPath", "updatedAt", "canDelete"):
            assert key in item, f"摘要项缺少字段 {key}：{item}"
        assert item.get("status") in ("pending", "approved", "pushed"), (
            f"列表只含待审核/已通过/已推送（已驳回与推送失败不在其中）：{item}"
        )
        assert "featureContent" not in item and "stepsContent" not in item, (
            f"摘要不应一次传输 feature/step 正文：{item}"
        )
    assert ctx["artifact_id"] in {item.get("id") for item in items}, (
        "待审核产物也应能在只读列表中预览"
    )


@when("我读取该产物的详情与测试依据")
def _when_read_detail_and_evidence(ctx):
    client = ctx["client"]
    ctx["detail_status"], ctx["detail_body"] = client.test_code_detail(ctx["artifact_id"])
    ctx["evidence_status"], ctx["evidence_body"] = client.evidence(ctx["artifact_id"])


@then("详情返回 feature 与 step 正文")
def _then_detail_has_content(ctx):
    status, body = ctx["detail_status"], ctx["detail_body"] or {}
    assert status == 200, f"详情应可读：status={status}, body={body}"
    feature = body.get("featureContent") or ""
    steps = body.get("stepsContent") or ""
    assert feature.strip(), f"详情应返回 feature 正文：{body}"
    assert "Feature:" in feature or "功能:" in feature, f"feature 正文应为 Gherkin：{feature[:200]}"
    assert "Scenario:" in feature or "场景:" in feature, f"feature 正文应含场景：{feature[:200]}"
    assert steps.strip(), f"详情应返回配套 step 正文：{body}"
    assert body.get("featurePath") and body.get("stepsPath")


@then("测试依据列表每一条都带有来源类型与仓库路径")
def _then_evidence_items(ctx):
    status, body = ctx["evidence_status"], ctx["evidence_body"] or {}
    assert status == 200, f"测试依据应可读：status={status}, body={body}"
    items = body.get("items") or []
    assert items, (
        "测试依据为空：生成期应把只读工具/索引概览读取过的源文件记为 evidence"
        "（AiEvidenceService.saveArtifactEvidence）"
    )
    for item in items:
        source_type = item.get("sourceType")
        assert source_type in ("repo_file", "requirement", "issue"), f"未知依据来源类型：{item}"
        if source_type == "repo_file":
            assert item.get("repoId") and item.get("path"), f"代码依据应带仓库与文件路径：{item}"
        else:
            assert item.get("sourceId"), f"需求/问题单依据应带来源 id：{item}"


# ---------------------------------------------------------------- 场景 5

@when("我基于最新代码对该产物发起重新生成")
def _when_regenerate(ctx):
    status, body = ctx["client"].update(
        ctx["artifact_id"], _generation_payload(_allow_read_provider_id(ctx), _model_id(ctx)))
    ctx["update_status"], ctx["update_body"] = status, body


@then("返回的新产物是待审核状态且 id 与原产物不同")
def _then_update_created_new_pending(ctx):
    status, body = ctx["update_status"], ctx["update_body"] or {}
    assert status == 200, f"重新生成应成功：status={status}, body={body}"
    assert body.get("id") and body.get("id") != ctx["artifact_id"], (
        f"更新必须产出新的待审核产物，而不是覆盖原产物：{body}"
    )
    assert body.get("status") == PENDING, f"重新生成的产物同样是待审核：{body}"
    assert body.get("sourceArtifactId") == ctx["artifact_id"], f"应标明来源产物：{body}"
    ctx["new_artifact_id"] = body["id"]


@then("响应同时给出测试仓现有内容与新内容及是否变化")
def _then_update_has_diff(ctx):
    body = ctx["update_body"] or {}
    for key in ("previousContent", "newContent", "changed", "featurePath", "framework"):
        assert key in body, f"更新响应应包含 {key} 以便复核差异：{body}"
    assert isinstance(body.get("previousContent"), str), (
        f"previousContent 应为测试仓当前内容（未推送时可为空串）：{body}"
    )
    assert str(body.get("newContent") or "").strip(), f"newContent 应为新生成的 feature 正文：{body}"
    expected_changed = (body.get("previousContent") or "") != (body.get("newContent") or "")
    assert body.get("changed") is expected_changed, (
        f"changed 应等于 previousContent 与 newContent 是否不同：{body}"
    )


@then("原产物状态与正文未被覆盖")
def _then_original_untouched(ctx):
    status, body = ctx["client"].test_code_detail(ctx["artifact_id"])
    assert status == 200, f"原产物详情应仍可读：status={status}, body={body}"
    original = ctx["original_detail"] or {}
    assert body.get("status") == original.get("status"), "重新生成不得改变原产物状态"
    assert body.get("featureContent") == original.get("featureContent"), "重新生成不得覆盖原产物正文"


# ---------------------------------------------------------------- 场景 6

@given("本项目已存在一条带源仓来源信息的 BDD feature 产物")
def _given_artifact_with_provenance(api, project_id, ctx):
    client = ctx.get("client") or BddTestApi(api, project_id)
    ctx["client"] = client
    artifact_id = _ensure_artifact(api, project_id, ctx)
    ctx["artifact_id"] = artifact_id
    status, body = client.artifacts()
    assert status == 200, f"产物陈旧/影响面列表应可读：status={status}, body={body}"
    rows = {row.get("id"): row for row in (body or {}).get("items") or []}
    row = rows.get(artifact_id)
    if not row or not row.get("sourceRepoId"):
        pytest.skip("该产物没有源仓 provenance（source_repo_id 为空），无法校验陈旧与影响面")


@when("我查询项目的产物陈旧与影响面列表")
def _when_read_staleness(ctx):
    ctx["staleness_status"], ctx["staleness_body"] = ctx["client"].artifacts()


@then("每条记录都给出是否陈旧、diff 是否可得与受影响文件")
def _then_staleness_shape(ctx):
    status, body = ctx["staleness_status"], ctx["staleness_body"] or {}
    assert status == 200, f"陈旧列表应可读：status={status}, body={body}"
    rows = body.get("items") or []
    assert rows, "项目内应有带 provenance 的产物"
    for row in rows:
        for key in ("id", "title", "status", "sourceRepoId", "sourceSha", "currentSha",
                    "stale", "diffAvailable", "affected", "matchedFiles", "sourceFiles"):
            assert key in row, f"陈旧/影响面记录缺少字段 {key}：{row}"
        assert isinstance(row.get("sourceFiles"), list) and isinstance(row.get("matchedFiles"), list)
        assert isinstance(row.get("stale"), bool), f"stale 应为布尔：{row}"
        assert isinstance(row.get("diffAvailable"), bool), f"diffAvailable 应为布尔：{row}"
        if row.get("affected"):
            assert row.get("stale") and row.get("matchedFiles"), (
                f"affected 只应在「陈旧且变更文件命中 source_files」时为真：{row}"
            )
            assert set(row["matchedFiles"]) <= set(row["sourceFiles"]), (
                f"命中文件应是读取文件清单的子集：{row}"
            )
    ctx["staleness_rows"] = rows


@then("陈旧记录给出生成时与当前源仓 sha 的差异")
def _then_stale_sha_differs(ctx):
    stale_rows = [row for row in ctx["staleness_rows"] if row.get("stale")]
    if not stale_rows:
        pytest.skip("源仓 HEAD 与生成时相同（暂无陈旧产物）：先更新源仓再校验 sha 差异")
    for row in stale_rows:
        assert row.get("sourceSha") and row.get("currentSha"), f"陈旧记录应给出两侧 sha：{row}"
        assert row.get("sourceSha") != row.get("currentSha"), f"stale=true 时两侧 sha 应不同：{row}"


@when("我查询该产物的影响面详情")
def _when_read_impact(ctx):
    ctx["impact_status"], ctx["impact_body"] = ctx["client"].impact(ctx["artifact_id"])


@then("该产物的受影响文件是它读取文件清单的子集")
def _then_impact_subset(ctx):
    status, body = ctx["impact_status"], ctx["impact_body"] or {}
    assert status == 200, f"影响面详情应可读：status={status}, body={body}"
    for key in ("id", "stale", "affected", "diffAvailable", "matchedFiles", "sourceFiles"):
        assert key in body, f"影响面详情缺少字段 {key}：{body}"
    assert body.get("id") == ctx["artifact_id"]
    assert set(body.get("matchedFiles") or []) <= set(body.get("sourceFiles") or []), (
        f"受影响文件必须是该产物 source_files 的子集：{body}"
    )
    listed = next(
        (row for row in ctx.get("staleness_rows") or [] if row.get("id") == ctx["artifact_id"]), None)
    if listed:
        assert listed.get("stale") == body.get("stale"), "列表与详情的陈旧判定应一致"
        assert sorted(listed.get("matchedFiles") or []) == sorted(body.get("matchedFiles") or []), (
            "列表与详情的影响面应一致"
        )


# ---------------------------------------------------------------- 场景 7

@given("我是项目管理员且项目已配置 pytest-bdd 测试仓")
def _given_admin_and_test_repo(api, project_id, ctx):
    client = BddTestApi(api, project_id)
    ctx["client"] = client
    status, body = client.features()
    assert status == 200, (
        f"项目应已配置可读的测试代码仓：status={status}, body={body}"
        "（缺失时先在项目详情添加，测试执行需要仓库就绪）"
    )
    ctx["repo_ref"] = (body or {}).get("ref")


@when("我对项目触发补全测试仓脚手架")
def _when_scaffold(ctx):
    status, body = ctx["client"].scaffold()
    if status in (403, 404):
        pytest.skip(f"当前令牌不是项目管理员（status={status}），补全脚手架仅管理员可触发")
    ctx["scaffold_status"], ctx["scaffold_body"] = status, body


@then("补全结果给出分支、已新增与已跳过的文件清单")
def _then_scaffold_result(ctx):
    status, body = ctx["scaffold_status"], ctx["scaffold_body"] or {}
    assert status == 200, f"补全脚手架应成功：status={status}, body={body}"
    for key in ("ok", "noChange", "branch", "added", "skipped", "error"):
        assert key in body, f"补全结果缺少字段 {key}：{body}"
    assert body.get("ok") is True, f"补全应成功（失败时给出可读 error）：{body}"
    assert body.get("branch"), f"补全应作用在推送分支上：{body}"
    assert isinstance(body.get("added"), list) and isinstance(body.get("skipped"), list)
    assert body.get("noChange") is (len(body["added"]) == 0), (
        f"noChange 应等于「没有新增文件」：{body}"
    )
    assert not (set(body["added"]) & set(body["skipped"])), (
        f"已存在（内容可能不同）的文件一律跳过，不与新增重叠：{body}"
    )


@then("再次补全不会新增文件（已存在的文件不被覆盖）")
def _then_scaffold_idempotent(ctx):
    status, body = ctx["client"].scaffold()
    assert status == 200, f"再次补全脚手架应成功：status={status}, body={body}"
    assert body.get("ok") is True, f"再次补全应成功：{body}"
    assert body.get("added") == [], f"幂等：已存在文件不应被再次新增（不覆盖）：{body}"
    assert body.get("noChange") is True, f"幂等：无变化时应标记 noChange：{body}"


@when("我在 BDD 查看器触发手动运行")
def _when_run_bdd(ctx):
    status, body = ctx["client"].run()
    if status in (403, 404):
        pytest.skip(f"当前令牌不是项目管理员（status={status}），手动运行仅管理员可触发")
    ctx["run_status"], ctx["run_body"] = status, body


@then("运行要么返回运行记录要么提示旧版运行未启用")
def _then_run_or_disabled(ctx):
    status, body = ctx["run_status"], ctx["run_body"] or {}
    assert status in (200, 422), f"运行入口只应返回运行记录或可读提示：status={status}, body={body}"
    if status == 422:
        # 运行默认关（app.bdd.runner.enabled=false），需给出可读提示
        assert "未启用" in str(body.get("error") or ""), f"运行关闭时应给出可读提示：{body}"
        return
    for key in ("id", "branch", "framework", "status", "command"):
        assert key in body, f"运行记录缺少字段 {key}：{body}"
    assert body.get("status") in ("passed", "failed", "error", "running"), f"运行状态异常：{body}"
    assert "log" in body, f"运行详情应回传日志：{body}"


@then("运行记录列表对本项目成员可读")
def _then_run_list_readable(ctx):
    status, body = ctx["client"].runs()
    assert status == 200, f"运行记录列表应可读：status={status}, body={body}"
    items = body.get("items")
    assert isinstance(items, list), f"运行记录应为列表：{body}"
    for item in items:
        for key in ("id", "branch", "status", "command"):
            assert key in item, f"运行记录缺少字段 {key}：{item}"
        assert "log" not in item, "列表不返回日志（日志只在运行详情返回）"


@then("浏览测试仓 feature 返回带路径与内容的 feature 列表")
def _then_browse_repo_features(ctx):
    status, body = ctx["client"].features(ctx.get("repo_ref"))
    assert status == 200, f"浏览测试仓 feature 应成功：status={status}, body={body}"
    for key in ("repoId", "ref", "features"):
        assert key in body, f"浏览结果缺少字段 {key}：{body}"
    assert isinstance(body.get("features"), list), f"features 应为列表：{body}"
    for feature in body["features"]:
        assert str(feature.get("path") or "").endswith(".feature"), (
            f"feature 路径应以 .feature 结尾：{feature}"
        )
        assert feature.get("name"), f"feature 应带文件名：{feature}"
        assert "content" in feature, f"feature 应返回正文供只读渲染：{feature}"


# ---------------------------------------------------------------- 场景 8

@given("我是项目管理员且测试仓的推送分支已有 feature 文件")
def _given_repo_has_features(api, project_id, ctx):
    client = BddTestApi(api, project_id)
    ctx["client"] = client
    status, body = client.features()
    assert status == 200, f"浏览测试仓 feature 应成功：status={status}, body={body}"
    features = (body or {}).get("features") or []
    if not features:
        pytest.skip("测试仓推送分支暂无 .feature 文件：先让 AI 产物过审并推送后再校验同步")
    ctx["repo_ref"] = (body or {}).get("ref")
    ctx["repo_features"] = features


@when("我对项目触发把测试仓 feature 与场景同步为测试用例")
def _when_sync_cases(ctx):
    status, body = ctx["client"].sync_cases()
    if status in (403, 404):
        pytest.skip(f"当前令牌不是项目管理员（status={status}），同步用例仅管理员可触发")
    ctx["sync_status"], ctx["sync_body"] = status, body


@then("同步结果给出 feature、模块与新建用例数量且没有错误")
def _then_sync_result(ctx):
    status, body = ctx["sync_status"], ctx["sync_body"] or {}
    assert status == 200, f"同步用例应成功：status={status}, body={body}"
    for key in ("projectId", "repoId", "ref", "features", "modules", "cases", "skipped", "error"):
        assert key in body, f"同步结果缺少字段 {key}：{body}"
    assert not body.get("error"), f"同步不应报错：{body}"
    assert body.get("features") >= 1, f"至少应处理一个测试仓 feature：{body}"
    assert body.get("modules") >= 0, f"模块数应为非负整数：{body}"
    assert body.get("cases") >= 0 and body.get("skipped") >= 0, f"用例/跳过数应为非负整数：{body}"
    assert body.get("ref"), f"同步应说明读取的推送分支：{body}"


@then("再次同步不会重复创建用例")
def _then_sync_is_insert_only(ctx):
    status, body = ctx["client"].sync_cases()
    assert status == 200, f"再次同步应成功：status={status}, body={body}"
    assert not body.get("error"), f"再次同步不应报错：{body}"
    assert body.get("cases") == 0, (
        f"insert-only：已存在的同名场景不应重复创建用例（应计入 skipped）：{body}"
    )