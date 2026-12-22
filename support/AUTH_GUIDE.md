# 环境认证与角色隔离

项目在「环境管理」中按环境配置认证角色。测试代码**禁止**硬编码用户名、密码、Token、CSRF 值或请求头秘密；运行时由平台通过环境变量 `BDD_AUTH_PROFILES` 注入当前环境的角色配置。

## 可用 helper（`support/auth.py`）

```python
from support import auth

auth.roles()                       # 当前环境可用角色 key 列表
creds = auth.credentials("admin")  # creds.username / creds.password（项目登录步骤使用）
admin = auth.role_client("admin")  # 自动带 admin 角色静态请求头与当前 CSRF 的 HTTP 客户端
admin.get("/api/orders")
```

- `auth.headers("admin")` 返回该角色全部静态请求头与当前 CSRF header；配置了动态 CSRF 但尚未取得值时抛出包含角色与 header 名的可读错误。
- `auth.role_client(role)` 每个角色使用独立 Session/Cookie，不要把不同角色的 Cookie 混用。
- `auth.playwright_context(browser, "admin")` 创建独立 BrowserContext 并注入静态请求头；多角色 UI 测试必须使用不同 Context。
- 用户名密码登录：使用 `auth.credentials(role)` 取账号，在项目 Page Object 或 step 的登录流程中完成登录；登录后可用 `auth.capture_csrf(...)` 注册动态 CSRF。
- 预留登录入口 `auth.login(page, role)`：默认给出可读提示；项目可通过 `auth.register_login_hook(fn)` 注册自己的登录实现。

## 动态 CSRF 捕获

按角色配置的来源或显式参数捕获，捕获后自动用于该角色后续请求：

```python
from support import auth

auth.capture_csrf("admin", response=login_response)                    # 按环境配置的来源
auth.capture_csrf_from_cookies("admin", admin.session.cookies, "XSRF-TOKEN")
auth.capture_csrf_from_json("admin", login_response, "data.csrfToken")
auth.capture_csrf_from_header("admin", login_response, "X-CSRF-Token")
auth.capture_csrf_from_page_meta("admin", page, 'meta[name="csrf-token"]')
```

- 角色之间的 Cookie / Session / CSRF 状态互相隔离。
- 只使用角色准则：针对 `admin` 权限场景引用 `admin`，普通用户场景引用 `user` 等；不要猜测不存在的角色，也不要读取或打印秘密值。
