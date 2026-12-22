"""环境认证角色运行时 helper（读取 BDD_AUTH_PROFILES，不包含任何配置或密钥）。"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from typing import Any, Callable, Mapping

AUTH_ENV = "BDD_AUTH_PROFILES"

_LOCK = threading.RLock()
_STATE: dict[str, dict[str, str]] = {}
_SESSIONS: dict[str, Any] = {}
_LOGIN_HOOK: Callable[..., Any] | None = None


class AuthError(RuntimeError):
    pass


@dataclass(repr=False)
class Credentials:
    username: str
    password: str

    def __repr__(self) -> str:
        return f"Credentials(username={self.username!r}, password='***')"


def _load() -> dict[str, Any]:
    raw = os.getenv(AUTH_ENV, "").strip()
    if not raw:
        return {"defaultRole": None, "roles": {}}
    try:
        data = json.loads(raw)
    except Exception as exc:
        raise AuthError("BDD_AUTH_PROFILES 不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise AuthError("BDD_AUTH_PROFILES 格式错误")
    roles = data.get("roles")
    if not isinstance(roles, dict):
        roles = {}
    return {"defaultRole": data.get("defaultRole"), "roles": roles}


def roles() -> list[str]:
    return list(_load()["roles"].keys())


def _role_name(role: str | None) -> str:
    data = _load()
    role_names = data["roles"]
    if role is None or str(role).strip() == "":
        default = data.get("defaultRole")
        if default and default in role_names:
            return str(default)
        if len(role_names) == 1:
            return next(iter(role_names))
        if not role_names:
            raise AuthError("当前环境未配置认证角色")
        raise AuthError(f"未指定认证角色，可用角色：{', '.join(role_names)}")
    name = str(role).strip()
    if name not in role_names:
        raise AuthError(f"环境未配置认证角色「{name}」，可用角色：{', '.join(role_names) or '无'}")
    return name


def role_config(role: str | None = None) -> dict[str, Any]:
    name = _role_name(role)
    cfg = _load()["roles"].get(name)
    if not isinstance(cfg, dict):
        raise AuthError(f"角色「{name}」配置格式错误")
    return cfg


def has_role(role: str) -> bool:
    return role in _load()["roles"]


def credentials(role: str | None = None) -> Credentials:
    name = _role_name(role)
    cfg = role_config(name)
    username = cfg.get("username")
    password = cfg.get("password")
    if not username or not password:
        raise AuthError(f"角色「{name}」缺少用户名/密码凭据")
    return Credentials(str(username), str(password))


def _state_for(name: str) -> dict[str, str]:
    with _LOCK:
        return _STATE.setdefault(name, {})


def set_csrf(role: str | None, token: str) -> str:
    name = _role_name(role)
    if token is None or str(token).strip() == "":
        raise AuthError(f"角色「{name}」CSRF token 不能为空")
    value = str(token).strip()
    _state_for(name)["csrf"] = value
    return value


def clear_csrf(role: str | None = None) -> None:
    name = _role_name(role)
    _state_for(name).pop("csrf", None)


def csrf_header_name(role: str | None = None) -> str | None:
    cfg = role_config(role)
    csrf = cfg.get("csrf")
    if isinstance(csrf, dict) and csrf.get("name"):
        return str(csrf["name"])
    return None


def headers(role: str | None = None, require_csrf: bool = True) -> dict[str, str]:
    name = _role_name(role)
    cfg = role_config(name)
    out: dict[str, str] = {}
    raw_headers = cfg.get("headers")
    if isinstance(raw_headers, list):
        for item in raw_headers:
            if isinstance(item, dict) and item.get("name"):
                out[str(item["name"])] = "" if item.get("value") is None else str(item["value"])
    csrf = cfg.get("csrf")
    if isinstance(csrf, dict) and csrf.get("name"):
        header = str(csrf["name"])
        state = _state_for(name)
        token = state.get("csrf") or csrf.get("value")
        if token is not None and str(token) != "":
            out[header] = str(token)
        elif require_csrf:
            raise AuthError(f"角色「{name}」缺少 CSRF token（header：{header}）")
    return out


def _find_cookie(cookies: Any, name: str) -> str | None:
    if cookies is None:
        return None
    if isinstance(cookies, Mapping):
        if name in cookies:
            return str(cookies[name])
        for key, value in cookies.items():
            if str(key).lower() == name.lower():
                return str(value)
        return None
    try:
        for c in cookies:
            if isinstance(c, Mapping) and str(c.get("name", "")).lower() == name.lower():
                return str(c.get("value"))
            if getattr(c, "name", None) and str(c.name).lower() == name.lower():
                return str(c.value)
    except TypeError:
        pass
    return None


def _response_header(response: Any, name: str) -> str | None:
    headers_obj = getattr(response, "headers", response if isinstance(response, Mapping) else None)
    if headers_obj is None:
        return None
    try:
        for key, value in headers_obj.items():
            if str(key).lower() == name.lower():
                return str(value)
    except Exception:
        pass
    return None


def _json_path(data: Any, path: str) -> Any:
    cur = data
    for raw in [p for p in str(path).replace("[", ".").replace("]", "").split(".") if p != ""]:
        if isinstance(cur, Mapping) and raw in cur:
            cur = cur[raw]
        elif isinstance(cur, (list, tuple)):
            try:
                cur = cur[int(raw)]
            except Exception as exc:
                raise AuthError(f"无法按路径 {path} 提取 CSRF token") from exc
        else:
            raise AuthError(f"无法按路径 {path} 提取 CSRF token")
    return cur


def capture_csrf_from_json(role: str | None, response: Any, json_path: str) -> str:
    try:
        data = response.json() if hasattr(response, "json") else response
    except Exception as exc:
        raise AuthError("无法解析登录响应 JSON 提取 CSRF token") from exc
    value = _json_path(data, json_path)
    return set_csrf(role, value)


def capture_csrf_from_header(role: str | None, response: Any, header_name: str) -> str:
    value = _response_header(response, header_name)
    if not value:
        name = _role_name(role)
        raise AuthError(f"角色「{name}」响应中未找到 CSRF header：{header_name}")
    return set_csrf(role, value)


def capture_csrf_from_cookies(role: str | None, cookies: Any, cookie_name: str) -> str:
    value = _find_cookie(cookies, cookie_name)
    if not value:
        name = _role_name(role)
        raise AuthError(f"角色「{name}」Cookie 中未找到 CSRF token：{cookie_name}")
    return set_csrf(role, value)


def capture_csrf_from_page_meta(role: str | None, page: Any, selector: str = 'meta[name="csrf-token"]') -> str:
    try:
        locator = page.locator(selector).first
        value = locator.get_attribute("content")
        if not value:
            value = locator.inner_text()
    except Exception as exc:
        raise AuthError(f"页面中未找到 CSRF meta：{selector}") from exc
    if not value:
        name = _role_name(role)
        raise AuthError(f"角色「{name}」页面中未找到 CSRF meta：{selector}")
    return set_csrf(role, str(value).strip())


def capture_csrf(role: str | None = None, *, response: Any = None, page: Any = None,
                 cookies: Any = None, token: str | None = None, source: Any = None,
                 json_path: str | None = None, header_name: str | None = None,
                 cookie_name: str | None = None, selector: str | None = None) -> str:
    if token is not None:
        return set_csrf(role, token)
    cfg = role_config(role)
    csrf = cfg.get("csrf") if isinstance(cfg.get("csrf"), dict) else {}
    src = source if source is not None else csrf.get("source")
    if isinstance(src, str):
        src = {"type": src, "key": ""}
    if not isinstance(src, Mapping):
        raise AuthError("未配置 CSRF 来源，请显式传入 token 或 capture_csrf 参数")
    src_type = str(src.get("type") or "none").lower()
    src_key = str(src.get("key") or "")
    if json_path:
        src_type, src_key = "json", json_path
    if header_name:
        src_type, src_key = "header", header_name
    if cookie_name:
        src_type, src_key = "cookie", cookie_name
    if selector:
        src_type, src_key = "meta", selector
    if src_type == "json":
        if response is None:
            raise AuthError("从响应 JSON 捕获 CSRF 需要 response")
        return capture_csrf_from_json(role, response, src_key)
    if src_type == "header":
        if response is None:
            raise AuthError("从响应头捕获 CSRF 需要 response")
        return capture_csrf_from_header(role, response, src_key)
    if src_type == "cookie":
        jar = cookies
        if jar is None and response is not None:
            jar = getattr(response, "cookies", None) or getattr(response, "headers", None)
        if jar is None and page is not None:
            jar = page.context.cookies()
        if jar is None:
            raise AuthError("从 Cookie 捕获 CSRF 需要 cookies、response 或 page")
        return capture_csrf_from_cookies(role, jar, src_key)
    if src_type == "meta":
        if page is None:
            raise AuthError("从页面 meta 捕获 CSRF 需要 page")
        return capture_csrf_from_page_meta(role, page, src_key or 'meta[name="csrf-token"]')
    raise AuthError("未配置可用的 CSRF 来源，请显式传入 token 或捕获参数")


def role_session(role: str | None = None):
    import requests

    name = _role_name(role)
    with _LOCK:
        session = _SESSIONS.get(name)
        if session is None:
            session = requests.Session()
            _SESSIONS[name] = session
        return session


def reset_role_session(role: str | None = None) -> None:
    name = _role_name(role)
    with _LOCK:
        session = _SESSIONS.pop(name, None)
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        _STATE.pop(name, None)


class RoleApiClient:
    def __init__(self, role: str | None = None, base_url: str | None = None,
                 session: Any = None, timeout: int = 30):
        self.role = _role_name(role)
        self.base_url = (base_url or os.getenv("API_BASE_URL", "")).rstrip("/")
        if not self.base_url:
            raise AuthError("缺少 API_BASE_URL：请在环境管理或执行环境中配置")
        self.session = session or role_session(self.role)
        self.timeout = timeout

    def request(self, method: str, path: str, **kwargs: Any):
        url = path if str(path).startswith(("http://", "https://")) else f"{self.base_url}/{str(path).lstrip('/')}"
        request_headers = dict(headers_for(self.role))
        given = kwargs.pop("headers", None)
        if given:
            request_headers.update({str(k): str(v) for k, v in dict(given).items()})
        kwargs.setdefault("timeout", self.timeout)
        return self.session.request(method, url, headers=request_headers, **kwargs)

    def get(self, path: str, **kwargs: Any):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any):
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any):
        return self.request("PUT", path, **kwargs)

    def delete(self, path: str, **kwargs: Any):
        return self.request("DELETE", path, **kwargs)


def headers_for(role: str | None = None) -> dict[str, str]:
    return headers(role)


def role_client(role: str | None = None, base_url: str | None = None, **kwargs: Any) -> RoleApiClient:
    return RoleApiClient(role=role, base_url=base_url, **kwargs)


def playwright_context(browser: Any, role: str | None = None, **context_kwargs: Any):
    given = context_kwargs.pop("extra_http_headers", None) or {}
    extra = dict(headers(role, require_csrf=False))
    extra.update({str(k): str(v) for k, v in dict(given).items()})
    return browser.new_context(extra_http_headers=extra, **context_kwargs)


def apply_page_headers(page: Any, role: str | None = None, require_csrf: bool = True) -> None:
    page.context.set_extra_http_headers(headers(role, require_csrf=require_csrf))


def register_login_hook(hook: Callable[..., Any]) -> None:
    global _LOGIN_HOOK
    _LOGIN_HOOK = hook


def login(page: Any, role: str | None = None, *args: Any, **kwargs: Any):
    if _LOGIN_HOOK is None:
        name = _role_name(role)
        raise AuthError(
            f"尚未实现项目登录流程（角色「{name}」）：请在测试/Page Object 中使用 "
            "support.auth.credentials(role) 并调用 support.auth.register_login_hook 注册项目登录方法"
        )
    return _LOGIN_HOOK(page, role, *args, **kwargs)
