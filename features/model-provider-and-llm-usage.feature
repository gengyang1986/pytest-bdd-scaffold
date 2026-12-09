# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/ModelProviderController.java
#     POST /api/model-providers                     新增供应商（仅 sysadmin）→ 201
#          body: name（必填）、slug（可选/唯一）、apiFormat（默认 openai）、baseUrl（必填）、
#                apiKey、models、allowCodeRead、modelsPath、modelsResultPath、modelsHeaders
#          apiKey 以 AES-GCM 加密落库，响应只回脱敏形式（如 sk-****abcd）+ hasApiKey
#     GET  /api/model-providers/{id}                详情（登录即可），同样只回脱敏 apiKey
#     POST /api/model-providers/{id}/invoke         启用：向第一个模型发一条消息 → 200 {reply, modelId, activated=true}
#                                                   未配置模型/Key 不可用 → 400；上游异常 → 502 {error}
#     POST /api/model-providers/{id}/deactivate     停用（仅 sysadmin）→ 200 {activated=false}
#     DELETE /api/model-providers/{id}              软删除（仅 sysadmin）→ 204
#   src/main/java/com/lambdatest/app/controller/LlmUsageController.java
#     GET  /api/llm-usage/summary?from&to          仅 sysadmin；默认近 30 天（to 为闭开区间上界）
#   src/main/java/com/lambdatest/app/service/LlmUsageService.java
#     响应 {from, to, users[{userId,userLabel,calls,promptTokens,completionTokens,totalTokens}],
#           totals{calls,promptTokens,completionTokens,totalTokens}}
#   src/main/java/com/lambdatest/app/controller/AuthController.java
#     POST /api/auth/login 为 application/x-protobuf，令牌通过 satoken 请求头携带
# 环境变量（「环境管理」提供，代码内不写默认账号/密钥）：
#   API_BASE_URL（或 UI_BASE_URL + /api）、SYSADMIN_USERNAME / SYSADMIN_PASSWORD
#   LLM_PROVIDER_BASE_URL / LLM_PROVIDER_API_KEY / LLM_PROVIDER_MODEL_ID（启用场景的真实上游）
@api
@model-provider
功能: 模型供应商管理与 LLM 调用用量

  背景:
    假设 我以系统管理员身份登录接口

  场景: 新增模型供应商并配置接入地址、密钥与是否允许读取代码
    当 我新增一个模型供应商，配置名称、接入地址、密钥与是否允许读取代码
    那么 接口响应状态码为 201
    并且 返回的供应商名称与接入地址应与提交内容一致
    并且 返回的密钥应脱敏且不包含明文密钥
    并且 返回的「允许读取代码」标记应为已允许
    并且 再次查询该供应商仍保留允许读取代码与脱敏密钥配置

  场景: 启用或停用模型供应商供 AI 功能使用
    假设 我已存在一个配置了模型与密钥的可用模型供应商
    当 我启用该模型供应商
    那么 接口响应状态码为 200
    并且 该供应商应处于启用状态并返回模型回复
    当 我停用该模型供应商
    那么 接口响应状态码为 200
    并且 停用后该供应商应处于停用状态

  场景: 查看 LLM 调用用量汇总
    当 我查询最近 30 天的 LLM 调用用量汇总
    那么 接口响应状态码为 200
    并且 汇总应包含时间范围、按用户明细与总量统计
    并且 汇总总量应等于各用户用量之和
    并且 汇总中的调用次数与 token 数应为非负整数