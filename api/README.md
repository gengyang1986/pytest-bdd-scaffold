# API 测试支撑

- 生成的 API 步骤放在仓库根 `tests/test_<name>.py`，feature 放在 `features/<name>.feature`。
- HTTP 调用优先使用 `api/client.py` 的 `ApiClient`，不要硬编码 baseUrl、Token 或账号。
- 接口契约文件放在 `openapi/`，文件名建议 `<service>.yaml` 或 `<service>.json`。
