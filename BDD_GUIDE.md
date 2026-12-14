# BDD 测试代码生成说明（pytest-bdd）

> **AI 生成或更新 feature / step 之前必须先读本文件。** 优先复用本测试仓已有目录、依赖、fixture 和 Page Object，不要另建一套工程结构。

## 1. 文件与命名

- feature：`features/<english_slug>.feature`
- step：`tests/test_<english_slug>.py`
- 文件名只使用小写英文、数字、下划线 `_`；禁止中文文件名和横杠 `-`。
- 一个 feature 对应一个配套 step 文件，使用 `scenarios("../features/<english_slug>.feature")` 绑定，路径必须与 feature 文件名完全一致。

## 2. Gherkin 标签 = pytest marker

- `Feature:` / `Scenario:` 上方的 `@api`、`@auth`、`@ui` 等标签会被 pytest-bdd 映射成 pytest marker。
- **标签直接写在 feature 中即可**，不要写 `pytest.mark.xxx` 装饰器；标签不能带空格，推荐小写字母、数字、下划线或短横线。
- `pytest.ini` 已显式声明常用业务标签；`conftest.py` 还会自动扫描 `features/**/*.feature` 并注册新标签，避免 `PytestUnknownMarkWarning`。
- 新增标签时优先在 `pytest.ini` 的 `markers` 中声明，保持 IDE / pytest 提示一致。
- 常用标签示例：`@api`、`@auth`、`@ui`、`@web`、`@mobile`、`@bdd`、`@data-factory`。按业务域复用已有标签，不要滥加。
- 只注册 feature 中实际存在的业务标签；`web` / `mobile` 已由 `pytest.ini` 预注册。

## 3. 环境变量

- 只读取变量名，不写默认 URL、账号、密码或 Token。
- 缺失变量时的断言/异常**必须写出具体变量名**，例如：
  ```python
  assert username and password, "缺少环境变量 LOGIN_USERNAME / LOGIN_PASSWORD"
  ```
- 地址变量必须区分用途：
  - **Web / UI 自动化：`BASE_URL`**（例如 `http://localhost:5173`），供 Playwright `page` fixture 和 `page.goto()` 使用。
  - **接口自动化：`API_BASE_URL`**（例如 `http://localhost:8080`），供 `api/client.py` 使用；不要用 `BASE_URL` 调接口。
- 登录有效/无效凭据使用项目「接口测试环境」中声明的变量名。
- 不要在 feature 或代码中写入真实密码/Token；healer 依赖变量名判断环境配置问题。

## 4. Step 与目录约定

- 配置读取：`support/env.py` 或 `os.getenv(...)`；HTTP 调用：`api/client.py`；页面对象：`pages/`。
- step 只编排业务流程，不堆砌 selector；UI 操作封装在 Page Object。
- 启用 Playwright 时使用模板的 `page` fixture；启用 Appium 时使用 `appium_driver` fixture；未启用对应能力时不要生成 Web/Mobile 测试。
- 数据工厂：执行时平台会把当前 run 的第 0 行注入为环境变量，step 只读变量名，不写死行值。

## 5. 执行与标签过滤

```bash
pytest
pytest -m api
pytest -m "auth and not mobile"
```

- `pytest.ini` 负责 `testpaths = tests`、`pythonpath = .`。
- marker 自动发现逻辑在 `conftest.py#pytest_configure`；如果手写了自定义 pytest 插件标签，也应在 feature/`pytest.ini` 中声明。

## 6. 生成前检查清单

- [ ] 已阅读本文件，并确认测试仓的 framework 是 pytest-bdd
- [ ] feature 与 step 文件名使用同一个英文下划线 slug
- [ ] feature 标签可直接使用，无需手工注册 marker
- [ ] 环境变量名与项目「接口测试环境」一致
- [ ] 缺失变量的断言包含具体变量名
- [ ] step 复用 `support/env.py`、`api/client.py`、`pages/` 与已有 fixture
