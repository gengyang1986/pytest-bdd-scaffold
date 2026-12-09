"""通知中心 BDD 步骤（pytest-bdd + requests）。

契约来源（源仓 backend_web）：
  src/main/java/com/lambdatest/app/controller/NotificationController.java
  src/main/java/com/lambdatest/app/service/NotificationService.java
  proto/notification.proto、proto/auth.proto

接口形态：
  GET  /api/notifications/list?unreadOnly=&page=&pageSize=  application/json
       -> 200 {total, unreadCount, notifications[{id,type,title,content,relatedType,relatedId,isRead,createdAt}]}
       total = 当前页条数（服务端 skip(page*pageSize).take(pageSize)），unreadCount = 该用户全量未读
  GET  /api/notifications/unread-count                      -> 200 {"count": n}
  POST /api/notifications/mark-read  {"notificationId": n}   -> 200 {"message":"Marked as read"}
  POST /api/notifications/mark-all-read                     -> 200 {"message":"All marked as read"}
  POST /api/notifications/delete  只有 protobuf 形态：
       DeleteNotificationRequest{int64 notification_id = 1} -> MessageResponse{message="Deleted"}
  以上接口未登录统一 401（AuthHelper.requireCurrentUserId）。

数据准备：每个场景现注册随机账号（通知数据从 0 开始、互不影响），
通知通过真实业务链路产生：新建需求 -> 状态流转到 developing / testing，
RequirementService 会给对应责任人下发 TASK 通知。baseUrl / 账号均由环境变量提供，不写死。
"""
import time
import uuid
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from api.client import ApiClient
from support.env import get
from utils import protobuf_min as pb

# 基于当前文件位置解析 feature 路径，避免工作目录不同导致的 FileNotFoundError
FEATURE_FILE = Path(__file__).resolve().parent.parent / "features" / "notification-center.feature"
assert FEATURE_FILE.is_file(), f"缺少 feature 文件：{FEATURE_FILE}"
scenarios(str(FEATURE_FILE))

PROTOBUF_CONTENT_TYPE = "application/x-protobuf"
JSON_CONTENT_TYPE = "application/json"

LIST_PATH = "/api/notifications/list"
UNREAD_COUNT_PATH = "/api/notifications/unread-count"
MARK_READ_PATH = "/api/notifications/mark-read"
MARK_ALL_READ_PATH = "/api/notifications/mark-all-read"
DELETE_PATH = "/api/notifications/delete"

PROJECTS_PATH = "/api/test-projects"
REQUIREMENTS_PATH = "/api/requirements"

REGISTER_OK_MESSAGE = "注册成功"
MARKED_READ_MESSAGE = "Marked as read"
ALL_MARKED_READ_MESSAGE = "All marked as read"
DELETED_MESSAGE = "Deleted"

WAIT_TIMEOUT_SECONDS = 15.0


def _api_root() -> str:
    """后端根地址只从环境变量读取；兼容 API_BASE_URL 带 /api 后缀的写法。"""
    raw = get("API_BASE_URL") or get("UI_BASE_URL") or get("BASE_URL")
    if not raw:
        pytest.skip("缺少 API_BASE_URL（或 UI_BASE_URL / BASE_URL）：请在「环境管理」中配置被测服务地址")
    root = raw.rstrip("/")
    if root.endswith("/api"):
        root = root[: -len("/api")]
    return root


@pytest.fixture(scope="session")
def api() -> ApiClient:
    return ApiClient(base_url=_api_root())


@pytest.fixture()
def ctx() -> dict:
    """场景内共享数据（每个场景一份）。"""
    return {}


def _json(resp) -> dict:
    try:
        return resp.json()
    except ValueError:
        raise AssertionError(f"响应不是合法 JSON（status={resp.status_code}）：{resp.text[:300]}")


class NotificationApi:
    """通知中心接口 + 前置数据接口的最小封装：只做调用与解析，断言留在步骤里。"""

    def __init__(self, client: ApiClient) -> None:
        self.client = client
        self.token: str | None = None

    def _headers(self, content_type: str | None = None) -> dict:
        headers = {"satoken": self.token} if self.token else {}
        if content_type:
            headers["Content-Type"] = content_type
            headers["Accept"] = content_type
        return headers

    # ---------- 认证（protobuf） ----------
    def register(self, username: str, email: str, password: str):
        body = pb.encode_message({1: username, 2: email, 3: password})
        return self.client.post("/api/auth/register", data=body,
                                headers=self._headers(PROTOBUF_CONTENT_TYPE))

    def login(self, username: str, password: str):
        body = pb.encode_message({1: username, 2: password})
        return self.client.post("/api/auth/login", data=body,
                                headers=self._headers(PROTOBUF_CONTENT_TYPE))

    # ---------- 前置数据（用业务链路造通知） ----------
    def create_project(self, name: str, code: str):
        return self.client.post(PROJECTS_PATH,
                                json={"name": name, "code": code, "status": "active"},
                                headers=self._headers(JSON_CONTENT_TYPE))

    def create_requirement(self, project_id: int, title: str, owner_id: int):
        return self.client.post(REQUIREMENTS_PATH,
                                json={"title": title, "projectId": project_id,
                                      "devOwnerId": owner_id, "status": "draft"},
                                headers=self._headers(JSON_CONTENT_TYPE))

    def update_requirement(self, requirement_id: int, title: str, status: str,
                           dev_owner_id: int, test_owner_id: int):
        return self.client.put(f"{REQUIREMENTS_PATH}/{requirement_id}",
                               json={"title": title, "status": status,
                                     "devOwnerId": dev_owner_id, "testOwnerId": test_owner_id},
                               headers=self._headers(JSON_CONTENT_TYPE))

    # ---------- 通知中心 ----------
    def list_notifications(self, unread_only: bool = False, page: int = 0, page_size: int = 20):
        return self.client.get(LIST_PATH,
                               params={"unreadOnly": "true" if unread_only else "false",
                                       "page": page, "pageSize": page_size},
                               headers=self._headers())

    def unread_count(self):
        return self.client.get(UNREAD_COUNT_PATH, headers=self._headers())

    def mark_read(self, notification_id: int):
        return self.client.post(MARK_READ_PATH, json={"notificationId": notification_id},
                                headers=self._headers(JSON_CONTENT_TYPE))

    def mark_all_read(self):
        return self.client.post(MARK_ALL_READ_PATH, headers=self._headers(JSON_CONTENT_TYPE))

    def delete_notification(self, notification_id: int):
        """删除接口只提供 protobuf 形态：DeleteNotificationRequest{int64 notification_id = 1}。

        int64 字段必须用 varint(0) 编码，不能用 protobuf_min.encode_message 的
        length-delimited 写法（那是给 string 字段用的）。
        """
        body = pb.encode_varint((1 << 3) | pb.WIRE_VARINT) + pb.encode_varint(int(notification_id))
        return self.client.post(DELETE_PATH, data=body,
                                headers=self._headers(PROTOBUF_CONTENT_TYPE))


def _fetch_list(ctx, unread_only: bool = False, page: int = 0, page_size: int = 50) -> dict:
    """拉一次通知列表并校验响应骨架。"""
    resp = ctx["api"].list_notifications(unread_only=unread_only, page=page, page_size=page_size)
    assert resp.status_code == 200, f"通知列表接口期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    payload = _json(resp)
    for key in ("total", "unreadCount", "notifications"):
        assert key in payload, f"通知列表响应缺少字段 {key}：{payload}"
    return payload


def _wait_unread_count(ctx, expected: int, timeout: float = WAIT_TIMEOUT_SECONDS) -> None:
    """未读数量是独立聚合查询，给一点最终一致性的等待窗口。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = ctx["api"].unread_count()
        assert resp.status_code == 200, f"未读数量接口期望 200，实际 {resp.status_code}：{resp.text[:300]}"
        last = _json(resp).get("count")
        if last == expected:
            return
        time.sleep(0.3)
    raise AssertionError(f"等待未读数量变为 {expected} 超时，当前 {last}")


def _seed_two_notifications(ctx) -> None:
    """用「需求状态流转」真实产生 2 条通知给当前用户（developing 通知开发责任人，testing 通知测试责任人）。"""
    notification_api = ctx["api"]
    suffix = ctx["suffix"]
    user_id = ctx["user_id"]
    title = f"BDD 通知种子需求 {suffix}"

    created = notification_api.create_requirement(ctx["project_id"], title, user_id)
    assert created.status_code == 201, (
        f"前置创建需求失败：status={created.status_code} body={created.text[:300]}"
    )
    requirement_id = _json(created)["id"]

    for status in ("developing", "testing"):
        updated = notification_api.update_requirement(requirement_id, title, status, user_id, user_id)
        assert updated.status_code == 200, (
            f"前置需求状态流转到 {status} 失败：status={updated.status_code} body={updated.text[:300]}"
        )

    ctx["requirement_id"] = requirement_id
    _wait_unread_count(ctx, 2)
    payload = _fetch_list(ctx, unread_only=False)
    assert payload["total"] == 2, f"前置通知数量异常：{payload}"
    ctx["notifications"] = payload["notifications"]


# ==================== Given ====================

@given("我登录了一个全新的通知测试账号")
def _given_fresh_notification_account(api, ctx):
    suffix = uuid.uuid4().hex[:12]
    account = {
        "username": f"qa_notify_{suffix}",
        "email": f"qa_notify_{suffix}@example.com",
        "password": f"Notify{suffix}9!",
    }
    notification_api = NotificationApi(api)

    registered = notification_api.register(**account)
    assert registered.status_code in (200, 201), (
        f"前置注册失败：status={registered.status_code} body={registered.text[:300]}"
    )
    register_message = pb.parse_message_response(registered.content) if registered.content else ""
    assert register_message == REGISTER_OK_MESSAGE, f"前置注册提示异常：{register_message!r}"

    logged_in = notification_api.login(account["username"], account["password"])
    assert logged_in.status_code == 200, (
        f"前置登录失败：status={logged_in.status_code} body={logged_in.text[:300]}"
    )
    parsed = pb.parse_auth_response(logged_in.content)
    notification_api.token = parsed["tokens"]["access_token"]
    assert notification_api.token, f"登录响应里没有 access_token：{parsed}"
    assert parsed["user"]["id"] > 0, f"登录响应缺少用户 id：{parsed['user']}"

    ctx.update({
        "api": notification_api,
        "account": account,
        "suffix": suffix,
        "user_id": parsed["user"]["id"],
    })

    # 通知由业务链路产生，先准备一个项目上下文（创建者自动成为项目成员 + 项目级 admin）
    project = notification_api.create_project(f"BDD 通知项目 {suffix}", f"qa_notify_{suffix}")
    assert project.status_code in (200, 201), (
        f"前置创建项目失败：status={project.status_code} body={project.text[:300]}"
    )
    ctx["project_id"] = _json(project)["id"]


@given("该账号有 2 条未读通知")
def _given_two_unread_notifications(ctx):
    _seed_two_notifications(ctx)


@given("该账号有 2 条通知且其中 1 条已被标记为已读")
def _given_one_of_two_marked_read(ctx):
    _seed_two_notifications(ctx)
    target = ctx["notifications"][0]
    marked = ctx["api"].mark_read(target["id"])
    assert marked.status_code == 200, (
        f"前置标记已读失败：status={marked.status_code} body={marked.text[:300]}"
    )
    ctx["read_id"] = target["id"]
    _wait_unread_count(ctx, 1)


# ==================== When ====================

@when("我查看通知列表第一页")
def _when_view_first_page(ctx):
    ctx["payload"] = _fetch_list(ctx, unread_only=False, page=0, page_size=20)


@when("我以只看未读的方式查看通知列表")
def _when_view_unread_only(ctx):
    ctx["payload"] = _fetch_list(ctx, unread_only=True, page=0, page_size=20)


@when("我把其中 1 条通知标记为已读")
def _when_mark_one_read(ctx):
    target = ctx["notifications"][0]
    ctx["marked_id"] = target["id"]
    ctx["response"] = ctx["api"].mark_read(target["id"])
    ctx["payload"] = _json(ctx["response"])


@when("我把全部通知标记为已读")
def _when_mark_all_read(ctx):
    ctx["response"] = ctx["api"].mark_all_read()
    ctx["payload"] = _json(ctx["response"])


@when("我删除其中 1 条通知")
def _when_delete_one(ctx):
    target = ctx["notifications"][0]
    ctx["deleted_id"] = target["id"]
    ctx["response"] = ctx["api"].delete_notification(target["id"])
    ctx["delete_message"] = (
        pb.parse_message_response(ctx["response"].content) if ctx["response"].content else ""
    )


# ==================== Then ====================

@then("通知列表接口应返回成功")
def _then_list_response_ok(ctx):
    payload = ctx["payload"]
    assert isinstance(payload.get("notifications"), list), f"notifications 应为数组：{payload}"
    assert payload["total"] == len(payload["notifications"]), (
        f"total 应等于当前页条数：total={payload['total']} 条数={len(payload['notifications'])}"
    )


@then(parsers.parse("通知列表应包含 {expected:d} 条通知"))
def _then_list_total(ctx, expected):
    payload = ctx["payload"]
    assert payload["total"] == expected, f"期望 {expected} 条通知，实际 total={payload['total']}"
    assert len(payload["notifications"]) == expected, (
        f"期望返回 {expected} 条通知明细，实际 {len(payload['notifications'])} 条"
    )


@then(parsers.parse("列表返回的未读数量应为 {expected:d}"))
def _then_list_unread_count(ctx, expected):
    actual = ctx["payload"]["unreadCount"]
    assert actual == expected, f"列表响应的 unreadCount 期望 {expected}，实际 {actual}"


@then(parsers.parse("未读数量接口应返回 {expected:d}"))
def _then_unread_count_api(ctx, expected):
    _wait_unread_count(ctx, expected, timeout=5.0)


@then("通知列表应按创建时间倒序排列")
def _then_sorted_by_created_at_desc(ctx):
    created = [item.get("createdAt") for item in ctx["payload"]["notifications"]]
    assert all(v is not None for v in created), f"存在 createdAt 为空的通知：{created}"
    assert created == sorted(created, reverse=True), f"通知未按创建时间倒序：{created}"


@then("每条通知都应包含必要字段")
def _then_each_notification_has_fields(ctx):
    items = ctx["payload"]["notifications"]
    assert items, "通知列表为空，无法校验字段"
    for item in items:
        for key in ("id", "type", "title", "isRead", "createdAt"):
            assert key in item, f"通知缺少字段 {key}：{item}"
        assert isinstance(item["isRead"], bool), f"isRead 应为布尔值：{item}"


@then("返回的通知应全部为未读")
def _then_all_returned_unread(ctx):
    items = ctx["payload"]["notifications"]
    assert items, "只看未读时列表为空，无法校验"
    read_ids = [item["id"] for item in items if item["isRead"]]
    assert not read_ids, f"只看未读时返回了已读通知：{read_ids}"


@then("已被标记的通知不应出现在未读列表中")
def _then_marked_not_in_unread(ctx):
    ids = [item["id"] for item in ctx["payload"]["notifications"]]
    assert ctx["read_id"] not in ids, f"已读通知 {ctx['read_id']} 仍出现在只看未读列表：{ids}"


@then("标记已读接口应返回成功")
def _then_mark_read_ok(ctx):
    resp = ctx["response"]
    assert resp.status_code == 200, f"标记已读接口期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    assert ctx["payload"].get("message") == MARKED_READ_MESSAGE, (
        f"标记已读提示期望 {MARKED_READ_MESSAGE!r}，实际 {ctx['payload'].get('message')!r}"
    )


@then("被我标记的通知在列表中应为已读")
def _then_marked_is_read(ctx):
    payload = _fetch_list(ctx, unread_only=False)
    matched = [item for item in payload["notifications"] if item["id"] == ctx["marked_id"]]
    assert matched, f"列表里找不到刚标记的通知 {ctx['marked_id']}：{payload['notifications']}"
    assert matched[0]["isRead"] is True, f"通知 {ctx['marked_id']} 仍是未读：{matched[0]}"


@then("全部已读接口应返回成功")
def _then_mark_all_read_ok(ctx):
    resp = ctx["response"]
    assert resp.status_code == 200, f"全部已读接口期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    assert ctx["payload"].get("message") == ALL_MARKED_READ_MESSAGE, (
        f"全部已读提示期望 {ALL_MARKED_READ_MESSAGE!r}，实际 {ctx['payload'].get('message')!r}"
    )


@then("我仍能看到 2 条通知且全部为已读")
def _then_still_visible_all_read(ctx):
    payload = _fetch_list(ctx, unread_only=False)
    items = payload["notifications"]
    assert len(items) == 2, f"全部已读后期望仍有 2 条通知，实际 {len(items)} 条：{items}"
    unread_ids = [item["id"] for item in items if not item["isRead"]]
    assert not unread_ids, f"全部已读后仍有未读通知：{unread_ids}"


@then("删除接口应返回成功")
def _then_delete_ok(ctx):
    resp = ctx["response"]
    assert resp.status_code == 200, f"删除接口期望 200，实际 {resp.status_code}：{resp.text[:300]}"
    assert ctx["delete_message"] == DELETED_MESSAGE, (
        f"删除提示期望 {DELETED_MESSAGE!r}，实际 {ctx['delete_message']!r}"
    )


@then("通知列表中不应再包含被删除的通知")
def _then_deleted_not_in_list(ctx):
    payload = _fetch_list(ctx, unread_only=False)
    items = payload["notifications"]
    ids = [item["id"] for item in items]
    assert ctx["deleted_id"] not in ids, f"被删除的通知 {ctx['deleted_id']} 仍在列表中：{ids}"
    assert payload["total"] == 1, f"删除后应只剩 1 条通知，实际 total={payload['total']}"