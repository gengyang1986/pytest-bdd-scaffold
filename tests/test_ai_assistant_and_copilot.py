"""AI 助手 / 统一会话 BDD 步骤（pytest-bdd + requests + 最小 protobuf 编解码）。

契约来源（源仓 backend_web @ main）：
  src/main/java/com/lambdatest/app/controller/AiChatController.java     （/api/ai/chat/**）
  src/main/java/com/lambdatest/app/controller/ChatThreadsController.java（/api/chat/threads、/api/chat/sessions）
  src/main/java/com/lambdatest/app/controller/AgentSessionController.java（/api/agent/sessions）
  src/main/java/com/lambdatest/app/controller/TestProjectController.java（项目成员）
  src/main/java/com/lambdatest/app/tool/AgentTools.java / AgentToolStreamer.java（工具活动与只读工具）
  proto/chat.proto（人类会话历史 protobuf）、proto/auth.proto（登录 protobuf）
  webapp/src/components/ai/AiChatDrawer.vue、webapp/src/services/aiApi.js（斜杠命令 /models、/skills）
说明：baseUrl、账号、项目数据全部来自环境管理/环境变量，不在代码里硬编码。
"""
from __future__ import annotations

import json
import uuid

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support import env
from utils import protobuf_min as pb
from utils.env import EnvironmentNotConfigured, api_base_url

scenarios("../features/ai-assistant-and-copilot.feature")

PROTOBUF_HEADERS = {"Content-Type": "application/x-protobuf", "Accept": "application/x-protobuf"}
JSON_HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}

# 只读工具白名单：AgentTools 里的查询类工具（与前端 AiChatDrawer.TOOL_LABELS 一致）
READONLY_TOOLS = {
    "get_recent_activity",
    "search_requirements", "get_requirement",
    "search_issues", "get_issue",
    "search_testcases", "get_testcase",
    "list_repos", "get_repo_overview", "get_repo_tree",
    "read_repo_file", "read_repo_files",
    "search_repo_code", "search_symbol",
}
# 会真正读取源仓内容的只读工具（AgentToolStreamer.REPO_TOOLS 的超集）
REPO_READ_TOOLS = {
    "list_repos", "get_repo_overview", "get_repo_tree",
    "read_repo_file", "read_repo_files", "search_repo_code", "search_symbol",
}

AI_THREAD_KINDS = {"ai-user", "ai-project", "ai-group"}
HUMAN_THREAD_KINDS = {"chat-direct", "chat-group"}
AI_SESSION_TYPES = {"user", "project", "group"}
AI_ROLES = {"user", "assistant"}
# 上游/配置类错误：这些属于环境问题，跳过而不是判定产品缺陷
UPSTREAM_ERROR_HINTS = ("上游返回", "调用模型失败", "APIKey", "限流", "模型没有返回任何内容", "供应商")


# ==================== fixtures ====================


@pytest.fixture(scope="session")
def api():
    try:
        base_url = api_base_url()
    except EnvironmentNotConfigured as exc:
        pytest.skip(str(exc))
    return ApiClient(base_url=base_url, timeout=60)


def _account():
    """测试账号只从环境变量读取（兼容多种命名）。"""
    username = env.get("QA_USERNAME") or env.get("TEST_USERNAME") or env.get("E2E_USERNAME")
    password = env.get("QA_PASSWORD") or env.get("TEST_PASSWORD") or env.get("E2E_PASSWORD")
    return username, password


@pytest.fixture(scope="session")
def session_user(api):
    username, password = _account()
    if not username or not password:
        pytest.skip(
            "缺少测试账号：请在「环境管理」配置 QA_USERNAME / QA_PASSWORD（或 TEST_USERNAME / TEST_PASSWORD）"
        )
    resp = api.post(
        "/auth/login",
        data=pb.encode_message({1: username, 2: password}),
        headers=PROTOBUF_HEADERS,
        timeout=30,
    )
    assert resp.status_code == 200, f"登录失败：status={resp.status_code}"
    parsed = pb.parse_auth_response(resp.content)
    token = parsed["tokens"]["access_token"]
    assert token, "登录响应未返回 access_token"
    api.session.headers.update({"satoken": token})
    return {"token": token, "id": parsed["user"]["id"], "username": parsed["user"]["username"] or username}


@pytest.fixture
def ctx():
    """场景内共享状态。"""
    return {}


@pytest.fixture
def created_group_chats(api, ctx):
    """记录本场景创建的群聊，测完清理，避免污染环境。"""
    ids = []
    ctx["created_group_chat_ids"] = ids
    yield ids
    for conversation_id in list(ids):
        api.delete(f"/chat/conversations/{conversation_id}", headers=JSON_HEADERS, timeout=20)


# ==================== 通用工具函数 ====================


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _my_project(api):
    resp = api.get("/test-projects/mine", headers=JSON_HEADERS)
    if resp.status_code != 200:
        return None
    for project in _json(resp) or []:
        if project.get("id"):
            return project
    return None


def _project_members(api, project_id):
    resp = api.get(f"/test-projects/{project_id}/members", headers=JSON_HEADERS)
    if resp.status_code != 200:
        return []
    return _json(resp) or []


def _history_snapshot(api):
    resp = api.get("/ai/chat/history", params={"limit": 50}, headers=JSON_HEADERS)
    assert resp.status_code == 200, f"/ai/chat/history 期望 200，实际 {resp.status_code}"
    messages = _json(resp).get("messages") or []
    return {"count": len(messages), "last_id": messages[-1].get("id") if messages else None}


def _read_sse(response):
    """把 SSE 流读成 [(event_name, data), ...]（按空行分帧）。"""
    events, name, data_lines = [], None, []
    for raw in response.iter_lines(decode_unicode=False):
        if raw is None:
            continue
        line = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
        if line == "":
            if data_lines:
                events.append((name or "message", "\n".join(data_lines)))
            name, data_lines = None, []
            continue
        if line.startswith("event:"):
            name = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())
    if data_lines:
        events.append((name or "message", "\n".join(data_lines)))
    return events


def _payload(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def _is_upstream_error(message):
    return any(hint in (message or "") for hint in UPSTREAM_ERROR_HINTS)


def _pb_varint_field(field_no, value):
    return pb.encode_varint((field_no << 3) | 0) + pb.encode_varint(int(value))


def _encode_chat_history_request(conversation_id, before_id=0, limit=20):
    """ChatHistoryRequest{1:conversation_id, 2:before_id, 3:limit}（proto3 零值省略）。"""
    buf = bytearray()
    buf += _pb_varint_field(1, conversation_id)
    if before_id:
        buf += _pb_varint_field(2, before_id)
    buf += _pb_varint_field(3, limit)
    return bytes(buf)


def _first_int(fields, field_no, default=0):
    values = fields.get(field_no)
    return int(values[0]) if values else default


def _first_str(fields, field_no, default=""):
    values = fields.get(field_no)
    return values[0].decode("utf-8", "replace") if values else default


def _decode_chat_history_response(raw):
    """ChatHistoryResponse{1:repeated ChatMessage}。"""
    messages = []
    for item in pb.decode_message(raw).get(1, []):
        fields = pb.decode_message(item)
        messages.append({
            "id": _first_int(fields, 1),
            "conversationId": _first_int(fields, 2),
            "senderId": _first_int(fields, 3),
            "content": _first_str(fields, 4),
            "createdAt": _first_int(fields, 5),
        })
    return messages


# ==================== Given ====================


@given("我已登录测试平台")
def _given_logged_in(session_user, ctx):
    ctx["user"] = session_user


@given("我已登录测试平台且所属项目还有其他成员")
def _given_logged_in_with_teammates(api, session_user, ctx):
    ctx["user"] = session_user
    project = _my_project(api)
    if not project:
        pytest.skip("当前测试账号没有可访问的项目：请在「环境管理」对应环境中准备带项目成员的账号")
    members = _project_members(api, project["id"])
    others = [m for m in members if m.get("userId") and m["userId"] != session_user["id"]]
    if not others:
        pytest.skip("项目内没有其他成员账号，无法验证单聊/群聊")
    ctx["project"] = project
    ctx["other_members"] = others


# ==================== When / Then：面板提问 + 只读工具分析源仓 ====================


@when("我在 AI 助手面板提问请助手分析当前项目的源仓代码")
def _when_ask_assistant(api, ctx):
    models_resp = api.get("/ai/chat/models", headers=JSON_HEADERS)
    assert models_resp.status_code == 200, f"/ai/chat/models 期望 200，实际 {models_resp.status_code}"
    providers = _json(models_resp).get("providers") or []
    if not providers:
        pytest.skip("环境未启用任何模型供应商（模型设置里没有点「启用」），无法验证 AI 助手提问")
    provider = next((p for p in providers if p.get("allowCodeRead") and p.get("models")), None) \
        or next((p for p in providers if p.get("models")), None)
    if not provider:
        pytest.skip("已启用的供应商都没有配置模型，无法验证 AI 助手提问")

    question = "请调用只读工具查看当前项目源仓的结构，简要说明主要模块与入口文件。"
    body = {
        "content": question,
        "providerId": provider["providerId"],
        "modelId": provider["models"][0].get("modelId"),
    }
    project = _my_project(api)
    if project:
        body["projectId"] = project["id"]

    response = api.post(
        "/ai/chat/stream",
        json=body,
        headers={"Accept": "text/event-stream"},
        stream=True,
        timeout=(10, 300),
    )
    try:
        assert response.status_code == 200, f"/ai/chat/stream 期望 200，实际 {response.status_code}"
        events = _read_sse(response)
    finally:
        response.close()

    assert events, "AI 对话流没有返回任何 SSE 事件"
    ctx["sse_events"] = events
    ctx["question"] = question
    ctx["provider"] = provider


@then("事件流的第一帧应是 meta 帧并给出供应商与模型信息")
def _then_first_frame_is_meta(ctx):
    name, data = ctx["sse_events"][0]
    if name == "error":
        message = _payload(data).get("message") or ""
        if _is_upstream_error(message):
            pytest.skip(f"模型供应商当前不可用：{message}")
        raise AssertionError(f"AI 对话一开始就返回 error 帧：{message}")
    assert name == "meta", f"第一帧应为 meta，实际 {name}"
    meta = _payload(data)
    assert meta.get("providerId"), f"meta 帧缺少 providerId：{meta}"
    assert meta.get("modelId"), f"meta 帧缺少 modelId：{meta}"
    assert meta.get("userMessageId"), f"meta 帧缺少 userMessageId（用户消息应先落库）：{meta}"


@then("回复过程中 AI 调用的工具都应属于只读工具白名单")
def _then_tools_are_readonly(ctx):
    tools = [p for p in (_payload(d) for n, d in ctx["sse_events"] if n == "tool") if p.get("name")]
    names = {t["name"] for t in tools}
    illegal = sorted(names - READONLY_TOOLS)
    assert not illegal, f"AI 助手调用了非只读工具：{illegal}（本轮全部工具：{sorted(names)}）"

    started = [t for t in tools if t.get("status") == "start"]
    if not started:
        pytest.skip("本轮模型未触发工具调用，无法验证只读工具的实际调用链")
    assert names & REPO_READ_TOOLS, (
        f"提问要求分析源仓，但本轮没有调用任何源仓只读工具：{sorted(names)}"
    )
    ctx["tool_names"] = sorted(names)


@then("事件流应以 done 或 error 帧结束")
def _then_stream_ends_with_done_or_error(ctx):
    name, data = ctx["sse_events"][-1]
    assert name in ("done", "error"), f"最后一帧应为 done 或 error，实际 {name}"
    if name == "error":
        message = _payload(data).get("message") or ""
        if _is_upstream_error(message):
            pytest.skip(f"模型供应商当前不可用：{message}")
        raise AssertionError(f"AI 对话以 error 帧结束：{message}")
    done = _payload(data)
    assert done.get("messageId"), f"done 帧缺少落库后的 messageId：{done}"


@then("助手回复应写入 AI 历史记录")
def _then_reply_persisted(api, ctx):
    resp = api.get("/ai/chat/history", params={"limit": 50}, headers=JSON_HEADERS)
    assert resp.status_code == 200, f"/ai/chat/history 期望 200，实际 {resp.status_code}"
    messages = _json(resp).get("messages") or []
    assert len(messages) >= 2, f"提问后历史应至少包含用户消息与助手回复，实际 {len(messages)} 条"

    user_message, assistant_message = messages[-2], messages[-1]
    assert user_message.get("role") == "user", f"倒数第二条应为用户提问，实际 {user_message.get('role')}"
    assert (user_message.get("content") or "").strip() == ctx["question"], (
        f"历史中的用户提问与发送内容不一致：{user_message.get('content')!r}"
    )
    assert assistant_message.get("role") == "assistant", f"最后一条应为助手回复，实际 {assistant_message.get('role')}"
    assert (assistant_message.get("content") or "").strip(), "助手回复内容为空却写入了历史"
    assert assistant_message.get("createdAt"), f"助手消息缺少 createdAt：{assistant_message}"


# ==================== When / Then：斜杠命令 ====================


@when(parsers.parse('我在 AI 助手输入框输入斜杠命令 "{command}"'))
def _when_slash_command(api, ctx, command):
    if "history_baseline" not in ctx:
        ctx["history_baseline"] = _history_snapshot(api)

    if command == "/models":
        resp = api.get("/ai/chat/models", headers=JSON_HEADERS)
    elif command == "/skills":
        resp = api.get("/ai/chat/skills", headers=JSON_HEADERS)
    else:
        raise AssertionError(f"未定义的斜杠命令：{command}")

    ctx["command"] = command
    ctx["command_response"] = resp


@then("助手面板应展示已启用供应商的模型列表")
def _then_model_list(ctx):
    resp = ctx["command_response"]
    assert resp.status_code == 200, f"/ai/chat/models 期望 200，实际 {resp.status_code}"
    body = _json(resp)
    providers = body.get("providers")
    assert isinstance(providers, list), f"响应缺少 providers 数组：{body}"
    for provider in providers:
        assert provider.get("providerId"), f"供应商缺少 providerId：{provider}"
        assert provider.get("name"), f"供应商缺少 name：{provider}"
        models = provider.get("models")
        assert isinstance(models, list), f"供应商缺少 models 数组：{provider}"
        for model in models:
            assert model.get("modelId"), f"模型缺少 modelId：{model}"
        leaked = {k for k in provider if "key" in k.lower() or "secret" in k.lower()}
        assert not leaked, f"模型选择器数据不应包含凭据字段：{leaked}"


@then("助手面板应展示技能目录与当前会话已加载的技能")
def _then_skill_list(ctx):
    resp = ctx["command_response"]
    assert resp.status_code == 200, f"/ai/chat/skills 期望 200，实际 {resp.status_code}"
    body = _json(resp)
    skills = body.get("skills")
    loaded = body.get("loaded")
    assert isinstance(skills, list), f"响应缺少 skills 数组：{body}"
    assert isinstance(loaded, list), f"响应缺少 loaded 数组（当前会话已加载技能）：{body}"
    for skill in skills:
        assert skill.get("id"), f"技能缺少 id：{skill}"
        assert skill.get("name"), f"技能缺少 name：{skill}"


@then("斜杠命令不应在 AI 历史中产生新的对话消息")
def _then_slash_command_has_no_side_effect(api, ctx):
    baseline = ctx["history_baseline"]
    after = _history_snapshot(api)
    assert after["count"] == baseline["count"], (
        f"斜杠命令不应写入对话消息，历史条数从 {baseline['count']} 变成 {after['count']}"
    )
    assert after["last_id"] == baseline["last_id"], (
        f"斜杠命令不应写入对话消息，最后一条消息 id 从 {baseline['last_id']} 变成 {after['last_id']}"
    )


# ==================== When / Then：统一会话列表与历史消息 ====================


@when("我打开 AI 助手面板查看统一会话列表")
def _when_open_session_list(api, ctx):
    threads = api.get("/chat/threads", headers=JSON_HEADERS)
    assert threads.status_code == 200, f"/chat/threads 期望 200，实际 {threads.status_code}"
    ctx["threads_body"] = _json(threads)

    sessions = api.get("/agent/sessions", headers=JSON_HEADERS)
    assert sessions.status_code == 200, f"/agent/sessions 期望 200，实际 {sessions.status_code}"
    ctx["sessions_body"] = _json(sessions)

    history = api.get("/ai/chat/history", params={"limit": 50}, headers=JSON_HEADERS)
    assert history.status_code == 200, f"/ai/chat/history 期望 200，实际 {history.status_code}"
    ctx["history_body"] = _json(history)


@then("会话列表应包含 AI 会话与人类会话的分类与预览")
def _then_threads_have_kinds(ctx):
    threads = ctx["threads_body"].get("threads")
    assert isinstance(threads, list), f"统一会话列表缺少 threads 数组：{ctx['threads_body']}"
    for thread in threads:
        for field in ("id", "kind", "name", "preview", "avatar", "lastActivityAt"):
            assert field in thread, f"会话项缺少字段 {field}：{thread}"
        assert thread["kind"] in AI_THREAD_KINDS | HUMAN_THREAD_KINDS, f"未知会话类别：{thread['kind']}"
        assert isinstance(thread["preview"], str), f"会话预览应为字符串：{thread}"

    sessions = ctx["sessions_body"].get("sessions")
    assert isinstance(sessions, list), f"AI 会话列表缺少 sessions 数组：{ctx['sessions_body']}"
    for session in sessions:
        assert session.get("type") in AI_SESSION_TYPES, f"未知 AI 会话类型：{session}"


@then("AI 助手的历史消息应包含角色与内容，并按时间从旧到新排列")
def _then_history_messages(ctx):
    messages = ctx["history_body"].get("messages")
    assert isinstance(messages, list), f"历史响应缺少 messages 数组：{ctx['history_body']}"
    ids = []
    for message in messages:
        assert message.get("role") in AI_ROLES, f"消息角色异常：{message}"
        assert isinstance(message.get("content"), str), f"消息内容应为字符串：{message}"
        assert message.get("createdAt"), f"消息缺少 createdAt：{message}"
        ids.append(message.get("id"))
    assert ids == sorted(ids), f"历史消息应按时间从旧到新排列，实际 id 顺序：{ids}"


# ==================== When / Then：私聊 / 群聊 / 聊天记录 ====================


@when("我与该项目的一位成员发起单聊")
def _when_start_direct_chat(api, ctx):
    member = ctx["other_members"][0]
    resp = api.post("/chat/sessions", json={"userIds": [member["userId"]]}, headers=JSON_HEADERS)
    body = _json(resp)
    assert resp.status_code == 201, f"发起单聊期望 201，实际 {resp.status_code}：{body}"
    assert body.get("kind") == "chat-direct", f"单聊会话类别应为 chat-direct：{body}"
    assert body.get("id"), f"单聊会话缺少 id：{body}"
    ctx["direct_chat"] = {"id": body["id"], "name": body.get("name"), "member": member}


@then("会话列表中应出现该私聊会话")
def _then_direct_thread_listed(api, ctx):
    direct = ctx["direct_chat"]
    resp = api.get("/chat/threads", headers=JSON_HEADERS)
    assert resp.status_code == 200, f"/chat/threads 期望 200，实际 {resp.status_code}"
    threads = _json(resp).get("threads") or []
    matched = [t for t in threads if t.get("id") == direct["id"] and t.get("kind") == "chat-direct"]
    assert matched, f"统一会话列表中找不到刚创建的私聊会话：{direct}"
    expected_name = direct["member"].get("username")
    if expected_name and expected_name != "—":
        assert matched[0].get("name") == expected_name, (
            f"私聊会话名应为对方用户名 {expected_name}，实际 {matched[0].get('name')}"
        )


@when("我选择项目中的多名成员创建群聊")
def _when_create_group_chat(api, ctx, created_group_chats):
    others = ctx["other_members"]
    if len(others) < 2:
        pytest.skip("项目内可用的其他成员不足两人，无法创建群聊")
    name = f"BDD 群聊 {uuid.uuid4().hex[:8]}"
    resp = api.post(
        "/chat/sessions",
        json={"userIds": [m["userId"] for m in others[:2]], "name": name},
        headers=JSON_HEADERS,
    )
    body = _json(resp)
    assert resp.status_code == 201, f"创建群聊期望 201，实际 {resp.status_code}：{body}"
    assert body.get("kind") == "chat-group", f"群聊会话类别应为 chat-group：{body}"
    assert body.get("id"), f"群聊会话缺少 id：{body}"
    created_group_chats.append(body["id"])
    ctx["group_chat"] = {"id": body["id"], "name": name}


@then("会话列表中应出现该群聊会话且名称与创建时一致")
def _then_group_thread_listed(api, ctx):
    group = ctx["group_chat"]
    resp = api.get("/chat/threads", headers=JSON_HEADERS)
    assert resp.status_code == 200, f"/chat/threads 期望 200，实际 {resp.status_code}"
    threads = _json(resp).get("threads") or []
    matched = [t for t in threads if t.get("id") == group["id"] and t.get("kind") == "chat-group"]
    assert matched, f"统一会话列表中找不到刚创建的群聊会话：{group}"
    assert matched[0].get("name") == group["name"], (
        f"群聊名称不一致：{matched[0].get('name')} != {group['name']}"
    )


@then("我应能查看该会话的聊天记录")
def _then_chat_history_readable(api, ctx):
    for chat in (ctx["direct_chat"], ctx["group_chat"]):
        resp = api.post(
            "/chat/history",
            data=_encode_chat_history_request(chat["id"], limit=20),
            headers=PROTOBUF_HEADERS,
            timeout=30,
        )
        assert resp.status_code == 200, f"/chat/history 期望 200，实际 {resp.status_code}"
        messages = _decode_chat_history_response(resp.content)
        for message in messages:
            assert message["conversationId"] == chat["id"], f"聊天记录不属于该会话：{message}"
            assert isinstance(message["content"], str), f"聊天记录内容应为字符串：{message}"
            assert message["senderId"], f"聊天记录缺少发送人：{message}"
            assert message["createdAt"], f"聊天记录缺少时间：{message}"