# Page Object 目录

把页面/组件的定位器与操作封装在 `pages/`，`tests/test_<feature>.py` 只负责把 Gherkin 步骤编排成业务流程。

约定：

- 一个页面/组件一个文件，例如 `pages/login_page.py`，类名 `LoginPage`。
- Web 页面对象接收 Playwright `page` fixture；Mobile 页面对象接收 `appium_driver` fixture。
- 页面对象只暴露业务动作与可读状态，不在页面对象里读取环境变量或硬编码账号/Token。
- 断言优先放在 step 中；页面对象可以返回文本、数量、URL 等可断言状态。
- 文件命名与目录层级按被测应用模块组织，例如 `pages/order/list_page.py`。

示例：

```python
class LoginPage:
    def __init__(self, page):
        self.page = page
        self.username = page.get_by_label("用户名")
        self.password = page.get_by_label("密码")
        self.submit = page.get_by_role("button", name="登录")

    def open(self, base_url: str) -> None:
        self.page.goto(f"{base_url}/login")

    def login(self, username: str, password: str) -> None:
        self.username.fill(username)
        self.password.fill(password)
        self.submit.click()
```

```python
@when("使用测试账号登录")
def login(login_page, username, password):
    login_page.open(BASE_URL)
    login_page.login(username, password)
```
