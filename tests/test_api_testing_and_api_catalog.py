"""接口测试与接口目录 BDD 步骤（pytest-bdd + api/client.py）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/ApiTestController.java
  src/main/java/com/lambdatest/app/controller/ApiCatalogController.java
  src/main/java/com/lambdatest/app/apitest/ApiTestEnvService.java
  src/main/java/com/lambdatest/app/apitest/ApiWhitelistService.java
  src/main/java/com/lambdatest/app/apitest/ApiTestHistoryService.java
  src/main/java/com/lambdatest/app/apicatalog/ApiCatalogService.java

环境变量（全部由「环境管理」提供，代码内不含默认地址 / 账号 / 令牌）：
  API_BASE_URL（或 UI_BASE_URL）
  API_TOKEN，或 API_USERNAME / API_PASSWORD（用于登录取令牌）
  API_TEST_PROJECT_ID、API_CATALOG_REPO_ID
  可选：API_CATALOG_REF、API_CATALOG_SPEC_PATH、API_TESTING_TARGET_BASE_URL
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from urllib.parse import urlparse

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support.env import get as env_get
from utils.env import EnvironmentNotConfigured, api_base_url

FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "api_testing_and_api_catalog.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

MASK = "****"


# ============================================================ fixtures

@pytest.fixture(scope="session")
def api_base():
    try:
        return api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def token(api_base):
    for name in ("API_TOKEN", "SATOKEN", "AUTH_TOKEN"):
        value = env_get(name)
        if value:
            return value
    username, password = env_get("API_USERNAME"), env_get("API_PASSWORD")
    if not (username and password):
        pytest.skip("缺少接口凭证：请配置 API_TOKEN，或 API_USERNAME / API_PASSWORD 以便登录取令牌")
    from utils import protobuf_min as pb

    client = ApiClient(base_url=api_base)
    resp = client.post(
        "/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers={"Content-Type": "application/x-protobuf", "Accept": "application/x-protobuf"},
        timeout=30,
    )
    if resp.status_code != 200:
        pytest.skip(f"登录获取令牌失败：status={resp.status_code}")
    parsed = pb.parse_auth_response(resp.content)
    access_token = (parsed.get("tokens") or {}).get("access_token")
    if not access_token:
        pytest.skip("登录响应中缺少 access_token")
    return access_token


@pytest.fixture(scope="session")
def api(api_base, token):
    client = ApiClient(base_url=api_base)
    client.session.headers.update({"Accept": "application/json", "satoken": token})
    return client


@pytest.fixture(scope="session")
def project_id():
    raw = env_get("API_TEST_PROJECT_ID")
    if not raw:
        pytest.skip("缺少环境变量 API_TEST_PROJECT_ID：请在环境管理中配置接口测试所在项目")
    return raw.strip()


@pytest.fixture(scope="session")
def repo_id():
    raw = env_get("API_CATALOG_REPO_ID")
    if not raw:
        pytest.skip("缺少环境变量 API_CATALOG_REPO_ID：请在环境管理中配置接口目录所在的仓库")
    return raw.strip()


@pytest.fixture(scope="session")
def ref():
    return env_get("API_CATALOG_REF")


@pytest.fixture
def ctx():
    """场景内共享数据 + 逆序执行的清理回调（还原白名单 / 删除环境 / 还原自动同步）。"""
    data = {"cleanup": []}
    yield data
    for fn in reversed(data["cleanup"]):
        try:
            fn()
        except Exception:  # noqa: BLE001 - 清理失败不影响用例结论
            pass


# ============================================================ 工具

def _p(project_id, suffix: str) -> str:
    return f"/projects/{project_id}{suffix}"


def _catalog(project_id, repo_id, suffix: str) -> str:
    return f"/projects/{project_id}/repos/{repo_id}/api-catalog{suffix}"


def _ref_params(ref):
    return {"ref": ref} if ref else {}


def _dump(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)[:2000]
    except (TypeError, ValueError):
        return str(value)[:2000]


def _remember(ctx, resp, label: str = ""):
    try:
        body = resp.json() if resp.content else None
    except ValueError:
        body = None
    ctx["last"] = {"status": resp.status_code, "body": body, "label": label}
    return body


def _target_base_url(api_base: str) -> str:
    """被测目标基础地址：优先环境变量，否则由被测服务地址推导（不硬编码）。"""
    return (env_get("API_TESTING_TARGET_BASE_URL") or api_base).rstrip("/")


def _host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _host_pattern(entry: str) -> str:
    """与 ApiWhitelistService.hostPattern 保持一致：条目 → host 或 `*` / `*.suffix`。"""
    raw = (entry or "").strip().lower()
    if not raw:
        return ""
    if raw == "*" or raw.startswith("*."):
        return raw
    idx = raw.find("://")
    if idx < 0:
        return raw
    rest = raw[idx + 3:]
    rest = rest.split("/")[0]
    if "@" in rest:
        rest = rest.split("@")[-1]
    if rest.startswith("["):
        close = rest.find("]")
        return rest[1:close] if close >= 0 else rest
    return rest.split(":")[0]


def _host_allowed(host: str, patterns) -> bool:
    """与 ApiWhitelistService.hostAllowed 保持一致：`*` / 精确 / `*.suffix`。"""
    entries = [str(p).strip().lower() for p in (patterns or []) if str(p).strip()]
    if not entries:
        return False
    if "*" in entries:
        return True
    host = (host or "").strip().lower()
    if host in entries:
        return True
    for pat in entries:
        if pat.startswith("*."):
            suffix = pat[1:]
            if host.endswith(suffix) and len(host) > len(suffix) and "." not in host[: len(host) - len(suffix)]:
                return True
    return False


def _whitelist_view(api, project_id):
    resp = api.get(_p(project_id, "/api-whitelist"), timeout=60)
    assert resp.status_code == 200, f"读取接口调试白名单失败：status={resp.status_code} body={resp.text[:500]}"
    return resp.json()


def _remember_whitelist_restore(api, project_id, ctx, original_project):
    hosts = ",".join(original_project) if original_project else ""

    def restore():
        api.put(_p(project_id, "/api-whitelist"), json={"hosts": hosts}, timeout=60)

    ctx["cleanup"].append(restore)


def _ensure_project_admin(api, project_id, ctx):
    """探测项目管理员权限：用当前项目值做一次等值写入（不改变语义），无权限则跳过。"""
    view = _whitelist_view(api, project_id)
    original = view.get("project")
    probe = ",".join(original) if original else ""
    resp = api.put(_p(project_id, "/api-whitelist"), json={"hosts": probe}, timeout=60)
    if resp.status_code in (403, 404):
        pytest.skip("当前账号在该项目没有管理员权限，无法执行环境 / 白名单 / 自动同步的写操作")
    assert resp.status_code == 200, f"探测项目管理员权限失败：status={resp.status_code} body={resp.text[:500]}"
    _remember_whitelist_restore(api, project_id, ctx, original)
    return resp.json()


def _ensure_whitelist_allows(api, project_id, ctx, base_url: str):
    """保证接口调试白名单放行目标主机（环境 baseUrl 校验依赖它）。"""
    view = _whitelist_view(api, project_id)
    patterns = [_host_pattern(e) for e in (view.get("effective") or [])]
    if _host_allowed(_host_of(base_url), patterns):
        return view
    entries = list(view.get("effective") or [])
    if base_url not in entries:
        entries.append(base_url)
    resp = api.put(_p(project_id, "/api-whitelist"), json={"hosts": ",".join(entries)}, timeout=60)
    if resp.status_code in (403, 404):
        pytest.skip("当前账号不是项目管理员，无法把接口测试目标主机加入白名单")
    assert resp.status_code == 200, f"准备接口调试白名单失败：status={resp.status_code} body={resp.text[:500]}"
    _remember_whitelist_restore(api, project_id, ctx, view.get("project"))
    return resp.json()


def _env_payload(base_url: str):
    suffix = uuid.uuid4().hex[:12]
    secret = f"sk-qa-{uuid.uuid4().hex}"  # 长度 > 8，便于校验「首3+****+末4」掩码
    plain_value = f"tenant-{suffix}"
    payload = {
        "name": f"qa-api-env-{suffix}",
        "baseUrl": base_url,
        "authType": "bearer",
        "authConfig": {"header": "Authorization"},
        "authSecret": {"token": secret},
        "variables": [
            {"name": "tenantCode", "secret": False, "value": plain_value},
            {"name": "signingKey", "secret": True, "value": secret},
        ],
    }
    return payload, {"secret": secret, "plain": plain_value}


def _create_env(api, api_base, project_id, ctx):
    payload, secrets = _env_payload(_target_base_url(api_base))
    ctx["env_payload"] = payload
    ctx["secrets"] = secrets
    resp = api.post(_p(project_id, "/api-environments"), json=payload, timeout=90)
    body = _remember(ctx, resp, "create-env")
    if resp.status_code == 201 and isinstance(body, dict) and body.get("id") is not None:
        env_id = body["id"]

        def cleanup():
            api.delete(_p(project_id, f"/api-environments/{env_id}"), timeout=60)

        ctx["cleanup"].append(cleanup)
        ctx["env_id"] = env_id
    return body


def _find_var(body, name):
    for item in (body or {}).get("variables") or []:
        if item.get("name") == name:
            return item
    return None


def _assert_masked_secret(item, what: str, plaintext: str):
    assert item.get("secret") is True, f"{what} 应标记 secret=true：{item}"
    assert "value" not in item, f"{what} 不得回传明文 value：{item}"
    assert item.get("hasValue") is True, f"{what} 应标记 hasValue=true：{item}"
    assert MASK in str(item.get("masked") or ""), f"{what} 应返回掩码：{item}"
    assert plaintext not in str(item.get("masked") or ""), f"{what} 掩码里不应含明文：{item}"


def _catalog_endpoints(api, project_id, repo_id, ref):
    resp = api.get(_catalog(project_id, repo_id, "/endpoints"), params=_ref_params(ref), timeout=90)
    assert resp.status_code == 200, f"读取接口目录端点失败：status={resp.status_code} body={resp.text[:500]}"
    return resp.json().get("endpoints") or []


def _sync_state(api, project_id, repo_id, ctx=None, remember=True):
    resp = api.get(_catalog(project_id, repo_id, "/sync"), timeout=60)
    body = _remember(ctx, resp, "sync") if (remember and ctx is not None) else (resp.json() if resp.content else None)
    return resp.status_code, body


def _set_auto_sync(api, project_id, repo_id, enabled: bool, ctx, remember: bool = True):
    resp = api.put(_catalog(project_id, repo_id, "/sync"), json={"autoSync": bool(enabled)}, timeout=60)
    return _remember(ctx, resp, "set-sync") if remember else resp


def _remember_sync_restore(api, project_id, repo_id, ctx):
    if ctx.get("sync_restore_registered"):
        return
    ctx["sync_restore_registered"] = True
    original = bool(ctx.get("auto_sync_original"))

    def restore():
        api.put(_catalog(project_id, repo_id, "/sync"), json={"autoSync": original}, timeout=60)

    ctx["cleanup"].append(restore)


def _keyword_from_path(path) -> str:
    raw = str(path or "")
    for seg in raw.split("/"):
        seg = seg.strip()
        if len(seg) >= 3 and "{" not in seg and "}" not in seg:
            return seg
    return raw.strip("/") or "api"


# ============================================================ Given

@given("当前账号具备项目管理员权限")
def _given_project_admin(api, project_id, ctx):
    _ensure_project_admin(api, project_id, ctx)


@given("接口调试白名单已包含接口测试目标主机")
def _given_whitelist_allows_target(api, api_base, project_id, ctx):
    target = _target_base_url(api_base)
    ctx["target_base_url"] = target
    _ensure_whitelist_allows(api, project_id, ctx, target)


@given("接口测试历史已清空")
def _given_history_cleared(api, project_id, ctx):
    resp = api.delete(_p(project_id, "/api-testing/history"), timeout=60)
    assert resp.status_code == 204, f"清空接口测试历史失败：status={resp.status_code} body={resp.text[:500]}"


@given("仓库已就绪且存在可导入的 OpenAPI 规格文件")
def _given_repo_has_spec(api, project_id, repo_id, ref, ctx):
    override = env_get("API_CATALOG_SPEC_PATH")
    if override:
        ctx["spec_path"] = override.strip()
        return
    resp = api.get(_catalog(project_id, repo_id, "/discover"), params=_ref_params(ref), timeout=180)
    assert resp.status_code == 200, f"扫描 OpenAPI 规格失败：status={resp.status_code} body={resp.text[:500]}"
    body = resp.json()
    importable = body.get("importable") or []
    if not importable:
        pytest.skip("该仓库在该 ref 下没有可导入的 OpenAPI 文件：" + str(body.get("message") or body))
    ctx["spec_path"] = importable[0]["path"]


@given("接口目录已导入规格并建立接口索引")
def _given_catalog_indexed(api, project_id, repo_id, ref, ctx):
    endpoints = _catalog_endpoints(api, project_id, repo_id, ref)
    if endpoints:
        ctx["endpoint_sample"] = endpoints[0]
        return
    disc = api.get(_catalog(project_id, repo_id, "/discover"), params=_ref_params(ref), timeout=180)
    assert disc.status_code == 200, f"扫描 OpenAPI 规格失败：status={disc.status_code} body={disc.text[:500]}"
    importable = disc.json().get("importable") or []
    if not importable:
        pytest.skip("该仓库在该 ref 下没有可导入的 OpenAPI 文件，跳过接口目录检索场景")
    for candidate in importable[:3]:
        payload = {"filePath": candidate["path"]}
        if ref:
            payload["ref"] = ref
        api.post(_catalog(project_id, repo_id, "/import"), json=payload, timeout=300)
        endpoints = _catalog_endpoints(api, project_id, repo_id, ref)
        if endpoints:
            ctx["endpoint_sample"] = endpoints[0]
            return
    pytest.skip("规格导入后仍未建立接口索引（描述文件可能不含 operation），跳过接口目录检索场景")


# ============================================================ When

@when("我新增一个包含基础地址、Bearer 认证与敏感变量的接口测试环境")
def _when_create_env(api, api_base, project_id, ctx):
    _create_env(api, api_base, project_id, ctx)


@when("我新建一个带敏感变量与认证密钥的接口测试环境")
def _when_create_env_for_detail(api, api_base, project_id, ctx):
    _create_env(api, api_base, project_id, ctx)


@when("我按 id 查询该接口测试环境详情")
def _when_get_env_detail(api, project_id, ctx):
    env_id = ctx.get("env_id")
    assert env_id is not None, f"前置环境创建未成功，无法查询详情：{_dump(ctx.get('last'))}"
    resp = api.get(_p(project_id, f"/api-environments/{env_id}"), timeout=60)
    _remember(ctx, resp, "env-detail")


@when("我保存一条接口测试请求历史")
def _when_save_history(api, api_base, project_id, ctx):
    payload = {
        "method": "GET",
        "url": f"{_target_base_url(api_base)}/qa-history/{uuid.uuid4().hex[:8]}",
        "headers": json.dumps({"Accept": "application/json"}, ensure_ascii=False),
        "body": "",
        "status": 200,
        "durationMs": 18,
        "responseBody": json.dumps({"ok": True}, ensure_ascii=False),
    }
    ctx["history_payload"] = payload
    resp = api.post(_p(project_id, "/api-testing/history"), json=payload, timeout=60)
    body = _remember(ctx, resp, "save-history")
    if isinstance(body, dict):
        ctx["history_id"] = body.get("id")
        ctx["history_url"] = body.get("url")


@when("我清空接口测试历史")
def _when_clear_history(api, project_id, ctx):
    resp = api.delete(_p(project_id, "/api-testing/history"), timeout=60)
    _remember(ctx, resp, "clear-history")


@when("我查看接口测试请求白名单")
def _when_view_whitelist(api, project_id, ctx):
    resp = api.get(_p(project_id, "/api-whitelist"), timeout=60)
    _remember(ctx, resp, "whitelist-view")


@when("我把项目白名单设置为接口测试目标主机")
def _when_set_project_whitelist(api, api_base, project_id, ctx):
    target = ctx.get("target_base_url") or _target_base_url(api_base)
    resp = api.put(_p(project_id, "/api-whitelist"), json={"hosts": target}, timeout=60)
    _remember(ctx, resp, "whitelist-set")


@when("我把项目白名单留空以恢复继承全局配置")
def _when_clear_project_whitelist(api, project_id, ctx):
    resp = api.put(_p(project_id, "/api-whitelist"), json={"hosts": ""}, timeout=60)
    _remember(ctx, resp, "whitelist-clear")


@when("我导入该 OpenAPI 规格文件")
def _when_import_spec(api, project_id, repo_id, ref, ctx):
    payload = {"filePath": ctx["spec_path"]}
    if ref:
        payload["ref"] = ref
    resp = api.post(_catalog(project_id, repo_id, "/import"), json=payload, timeout=300)
    _remember(ctx, resp, "import-spec")


@when("我刷新接口目录")
def _when_refresh_catalog(api, project_id, repo_id, ref, ctx):
    payload = {"ref": ref} if ref else {}
    resp = api.post(_catalog(project_id, repo_id, "/refresh"), json=payload, timeout=300)
    _remember(ctx, resp, "refresh-catalog")


@when("我用索引中已有的路径片段搜索端点")
def _when_search_endpoints(api, project_id, repo_id, ref, ctx):
    sample = ctx.get("endpoint_sample") or {}
    keyword = _keyword_from_path(sample.get("path"))
    ctx["keyword"] = keyword
    params = dict(_ref_params(ref))
    params["q"] = keyword
    resp = api.get(_catalog(project_id, repo_id, "/endpoints"), params=params, timeout=90)
    body = _remember(ctx, resp, "search-endpoints")
    ctx["search_result"] = body if isinstance(body, dict) else {}


@when("我查看接口目录同步状态")
def _when_view_sync_state(api, project_id, repo_id, ctx):
    _sync_state(api, project_id, repo_id, ctx)


@when("我开启接口目录自动同步")
def _when_enable_auto_sync(api, project_id, repo_id, ctx):
    _, body = _sync_state(api, project_id, repo_id, ctx, remember=False)
    ctx["auto_sync_original"] = bool((body or {}).get("autoSync"))
    _remember_sync_restore(api, project_id, repo_id, ctx)
    _set_auto_sync(api, project_id, repo_id, True, ctx)


@when("我关闭接口目录自动同步")
def _when_disable_auto_sync(api, project_id, repo_id, ctx):
    if not ctx.get("sync_restore_registered"):
        _, body = _sync_state(api, project_id, repo_id, ctx, remember=False)
        ctx["auto_sync_original"] = bool((body or {}).get("autoSync"))
        _remember_sync_restore(api, project_id, repo_id, ctx)
    _set_auto_sync(api, project_id, repo_id, False, ctx)


# ============================================================ Then

@then(parsers.parse("接口应返回状态码 {code:d}"))
def _then_status_code(ctx, code):
    last = ctx.get("last") or {}
    actual = last.get("status")
    assert actual == code, (
        f"期望状态码 {code}，实际 {actual}（{last.get('label')}）；响应体：{_dump(last.get('body'))}"
    )


@then("返回的环境基础地址与创建时一致")
def _then_env_base_url_matches(ctx):
    body = ctx["last"]["body"] or {}
    expected = (ctx.get("env_payload") or {}).get("baseUrl")
    assert expected, "前置环境创建载荷缺失 baseUrl"
    assert body.get("baseUrl") == expected, f"baseUrl 不一致：期望 {expected}，实际 {body.get('baseUrl')}"


@then("普通变量应回传明文值")
def _then_plain_variable_returned(ctx):
    body = ctx["last"]["body"] or {}
    item = _find_var(body, "tenantCode")
    assert item is not None, f"环境返回中缺少普通变量 tenantCode：{_dump(body.get('variables'))}"
    assert item.get("secret") is False, f"tenantCode 不应标记为敏感变量：{item}"
    assert item.get("value") == ctx["secrets"]["plain"], f"普通变量值不一致：{item}"


@then("敏感变量只返回掩码且不含明文")
def _then_secret_variable_masked(ctx):
    body = ctx["last"]["body"] or {}
    item = _find_var(body, "signingKey")
    assert item is not None, f"环境返回中缺少敏感变量 signingKey：{_dump(body.get('variables'))}"
    _assert_masked_secret(item, "敏感变量 signingKey", ctx["secrets"]["secret"])
    assert ctx["secrets"]["secret"] not in _dump(body), "环境返回体中出现敏感变量明文"


@then("认证密钥只返回掩码且标记为已设置")
def _then_auth_secret_masked(ctx):
    body = ctx["last"]["body"] or {}
    assert body.get("hasAuthSecret") is True, f"hasAuthSecret 应为 true：{_dump(body.get('hasAuthSecret'))}"
    info = body.get("authSecretInfo") or {}
    entry = info.get("token")
    assert entry is not None, f"authSecretInfo 中缺少 token 掩码信息：{_dump(info)}"
    assert entry.get("hasValue") is True, f"token 应标记 hasValue=true：{entry}"
    assert MASK in str(entry.get("masked") or ""), f"token 应返回掩码：{entry}"
    assert ctx["secrets"]["secret"] not in _dump(body), "环境返回体中出现认证密钥明文"


@then("环境详情中不应出现任何密钥明文")
def _then_detail_has_no_plaintext(ctx):
    body = ctx["last"]["body"] or {}
    dumped = _dump(body)
    for key in ("secret", "plain"):
        value = ctx["secrets"][key]
        assert value not in dumped, f"环境详情中出现了 {key} 的明文：{dumped}"


@then("敏感变量与认证密钥都应带掩码且标记为已设置")
def _then_detail_masked(ctx):
    body = ctx["last"]["body"] or {}
    secrets = ctx["secrets"]
    secret_vars = [v for v in body.get("variables") or [] if v.get("secret") is True]
    assert secret_vars, f"环境详情中应包含敏感变量：{_dump(body.get('variables'))}"
    for item in secret_vars:
        _assert_masked_secret(item, f"敏感变量 {item.get('name')}", secrets["secret"])
    assert body.get("hasAuthSecret") is True, f"hasAuthSecret 应为 true：{_dump(body.get('hasAuthSecret'))}"
    info = body.get("authSecretInfo") or {}
    assert info, f"authSecretInfo 不应为空：{_dump(info)}"
    for name, entry in info.items():
        assert entry.get("hasValue") is True, f"认证密钥 {name} 应标记 hasValue=true：{entry}"
        assert MASK in str(entry.get("masked") or ""), f"认证密钥 {name} 应返回掩码：{entry}"


@then("历史列表应包含刚保存的请求")
def _then_history_contains(api, project_id, ctx):
    resp = api.get(_p(project_id, "/api-testing/history"), timeout=60)
    body = _remember(ctx, resp, "list-history")
    assert resp.status_code == 200, f"读取接口测试历史失败：status={resp.status_code} body={resp.text[:500]}"
    items = (body or {}).get("history") or []
    ids = [item.get("id") for item in items]
    assert ctx.get("history_id") in ids, f"历史列表未包含刚保存的记录（id={ctx.get('history_id')}）：{ids[:10]}"


@then("历史列表应为空")
def _then_history_empty(api, project_id, ctx):
    resp = api.get(_p(project_id, "/api-testing/history"), timeout=60)
    body = _remember(ctx, resp, "list-history")
    assert resp.status_code == 200, f"读取接口测试历史失败：status={resp.status_code} body={resp.text[:500]}"
    items = (body or {}).get("history") or []
    assert items == [], f"清空后历史列表应为空，实际仍有 {len(items)} 条：{_dump(items[:3])}"


@then("白名单视图应返回全局、项目、生效与继承标记")
def _then_whitelist_view_shape(ctx):
    body = ctx["last"]["body"] or {}
    for key in ("global", "project", "effective", "inherited"):
        assert key in body, f"白名单视图缺少字段 {key}：{_dump(body)}"
    assert isinstance(body["global"], list), f"global 应为数组：{_dump(body['global'])}"
    assert isinstance(body["effective"], list), f"effective 应为数组：{_dump(body['effective'])}"
    assert isinstance(body["inherited"], bool), f"inherited 应为布尔值：{_dump(body['inherited'])}"


@then("白名单视图中的项目级条目应包含目标主机且不再继承全局配置")
def _then_whitelist_project_set(ctx):
    body = ctx["last"]["body"] or {}
    target = ctx.get("target_base_url")
    project_entries = body.get("project") or []
    assert target in project_entries, f"项目级白名单应包含目标条目 {target}：{_dump(project_entries)}"
    assert body.get("inherited") is False, f"设置项目级覆盖后 inherited 应为 false：{_dump(body.get('inherited'))}"
    assert target in (body.get("effective") or []), f"生效白名单应包含目标条目：{_dump(body.get('effective'))}"


@then("白名单视图应恢复继承全局配置")
def _then_whitelist_inherited(ctx):
    body = ctx["last"]["body"] or {}
    assert body.get("project") is None, f"清空项目级覆盖后 project 应为 null：{_dump(body.get('project'))}"
    assert body.get("inherited") is True, f"清空项目级覆盖后 inherited 应为 true：{_dump(body.get('inherited'))}"
    assert (body.get("effective") or []) == (body.get("global") or []), (
        f"生效白名单应回落到全局配置：effective={_dump(body.get('effective'))} global={_dump(body.get('global'))}"
    )


@then("导入结果状态应为 imported 或 unchanged")
def _then_import_status(ctx):
    body = ctx["last"]["body"] or {}
    status = body.get("status")
    assert status in ("imported", "unchanged"), f"导入结果状态异常：{_dump(body)}"
    if status == "imported":
        assert body.get("endpointCount") is not None, f"导入成功后应返回 endpointCount：{_dump(body)}"


@then("刷新结果应返回仓库标识与变更标记")
def _then_refresh_result(ctx, repo_id):
    body = ctx["last"]["body"] or {}
    assert str(body.get("repoId")) == str(repo_id), f"刷新结果 repoId 不一致：{_dump(body)}"
    assert isinstance(body.get("changed"), bool), f"刷新结果应返回布尔型 changed：{_dump(body)}"


@then("搜索结果的命中数应大于 0")
def _then_search_total(ctx):
    body = ctx.get("search_result") or {}
    total = body.get("total")
    assert isinstance(total, int) and total > 0, (
        f"关键字 {ctx.get('keyword')!r} 的命中数应大于 0：{_dump(body)}"
    )


@then("命中端点应包含该路径片段")
def _then_search_hits_contain_keyword(ctx):
    keyword = str(ctx.get("keyword") or "").lower()
    hits = (ctx.get("search_result") or {}).get("endpoints") or []
    assert any(keyword in str(hit.get("path") or "").lower() for hit in hits), (
        f"命中端点中应包含路径片段 {keyword!r}：{_dump([h.get('path') for h in hits[:10]])}"
    )


@then("同步状态应返回布尔型自动同步开关")
def _then_sync_state_shape(ctx, repo_id):
    body = ctx["last"]["body"] or {}
    assert str(body.get("repoId")) == str(repo_id), f"同步状态 repoId 不一致：{_dump(body)}"
    assert isinstance(body.get("autoSync"), bool), f"autoSync 应为布尔值：{_dump(body.get('autoSync'))}"
    for key in ("lastSyncedSha", "lastSyncAt", "lastError"):
        assert key in body, f"同步状态缺少字段 {key}：{_dump(body)}"


@then(parsers.parse("自动同步开关应为 {expected}"))
def _then_auto_sync_is(ctx, expected):
    want = str(expected).strip().lower() == "true"
    body = ctx["last"]["body"] or {}
    assert body.get("autoSync") is want, f"期望 autoSync={want}，实际：{_dump(body)}"


@then(parsers.parse("再次查询同步状态时自动同步开关应为 {expected}"))
def _then_auto_sync_persisted(api, project_id, repo_id, ctx, expected):
    want = str(expected).strip().lower() == "true"
    status, body = _sync_state(api, project_id, repo_id, ctx)
    assert status == 200, f"读取同步状态失败：status={status} body={_dump(body)}"
    assert (body or {}).get("autoSync") is want, f"再次查询期望 autoSync={want}，实际：{_dump(body)}"