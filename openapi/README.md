# OpenAPI 契约

把被测服务的 OpenAPI/Swagger 文件放在此目录，供测试生成与代码审查读取。

约定：

- 文件名：`<service>.yaml`、`<service>.yml` 或 `<service>.json`
- 不放凭据、Token、真实账号或生产密钥
- 一个服务一个文件；多版本用文件名后缀区分，例如 `order-v1.yaml`
