# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/ApiTestController.java
#     POST/GET/DELETE /api/projects/{projectId}/api-environments、/api-testing/history、/api-whitelist
#   src/main/java/com/lambdatest/app/controller/ApiCatalogController.java
#     /api/projects/{projectId}/repos/{repoId}/api-catalog/{discover,import,refresh,endpoints,sync}
#   src/main/java/com/lambdatest/app/apitest/ApiTestEnvService.java（敏感变量/认证秘密只回掩码：首3+****+末4，长度<8 给 ****）
#   src/main/java/com/lambdatest/app/apitest/ApiWhitelistService.java（项目级覆盖优先，空值=删除覆盖恢复继承全局）
#   src/main/java/com/lambdatest/app/apitest/ApiTestHistoryService.java（每用户每项目保留最近 100 条，DELETE 清空本人记录）
#   src/main/java/com/lambdatest/app/apicatalog/ApiCatalogService.java（导入幂等 status=imported/unchanged，失败 422 且不替换当前版本）
#
# 执行环境变量（由「环境管理」提供，代码内不写默认地址、账号与令牌）：
#   API_BASE_URL（或 UI_BASE_URL）、API_TOKEN（或 API_USERNAME / API_PASSWORD 用于登录取令牌）
#   API_TEST_PROJECT_ID、API_CATALOG_REPO_ID；可选 API_CATALOG_REF、API_CATALOG_SPEC_PATH、API_TESTING_TARGET_BASE_URL
#
# 说明：写环境/白名单/自动同步需要项目管理员权限；历史记录为当前登录用户维度，清空操作只影响本账号。
@api
@api_catalog
功能: 接口测试与接口目录

  场景: 新增接口测试环境并配置基础地址、认证与变量
    假设 当前账号具备项目管理员权限
    并且 接口调试白名单已包含接口测试目标主机
    当 我新增一个包含基础地址、Bearer 认证与敏感变量的接口测试环境
    那么 接口应返回状态码 201
    并且 返回的环境基础地址与创建时一致
    并且 普通变量应回传明文值
    并且 敏感变量只返回掩码且不含明文
    并且 认证密钥只返回掩码且标记为已设置

  场景: 查看环境详情时敏感变量与密钥以掩码返回
    假设 当前账号具备项目管理员权限
    并且 接口调试白名单已包含接口测试目标主机
    当 我新建一个带敏感变量与认证密钥的接口测试环境
    那么 接口应返回状态码 201
    当 我按 id 查询该接口测试环境详情
    那么 接口应返回状态码 200
    并且 环境详情中不应出现任何密钥明文
    并且 敏感变量与认证密钥都应带掩码且标记为已设置

  场景: 保存与清空接口测试历史记录
    假设 接口测试历史已清空
    当 我保存一条接口测试请求历史
    那么 接口应返回状态码 201
    并且 历史列表应包含刚保存的请求
    当 我清空接口测试历史
    那么 接口应返回状态码 204
    并且 历史列表应为空

  场景: 维护接口测试请求白名单
    假设 当前账号具备项目管理员权限
    当 我查看接口测试请求白名单
    那么 接口应返回状态码 200
    并且 白名单视图应返回全局、项目、生效与继承标记
    当 我把项目白名单设置为接口测试目标主机
    那么 白名单视图中的项目级条目应包含目标主机且不再继承全局配置
    当 我把项目白名单留空以恢复继承全局配置
    那么 白名单视图应恢复继承全局配置

  场景: 导入 OpenAPI 规格并刷新接口目录
    假设 仓库已就绪且存在可导入的 OpenAPI 规格文件
    当 我导入该 OpenAPI 规格文件
    那么 接口应返回状态码 200
    并且 导入结果状态应为 imported 或 unchanged
    当 我刷新接口目录
    那么 接口应返回状态码 200
    并且 刷新结果应返回仓库标识与变更标记

  场景: 在接口目录中搜索端点并查看同步状态
    假设 接口目录已导入规格并建立接口索引
    当 我用索引中已有的路径片段搜索端点
    那么 搜索结果的命中数应大于 0
    并且 命中端点应包含该路径片段
    当 我查看接口目录同步状态
    那么 接口应返回状态码 200
    并且 同步状态应返回布尔型自动同步开关

  场景: 开启或关闭接口目录自动同步
    假设 当前账号具备项目管理员权限
    当 我开启接口目录自动同步
    那么 接口应返回状态码 200
    并且 自动同步开关应为 true
    并且 再次查询同步状态时自动同步开关应为 true
    当 我关闭接口目录自动同步
    那么 接口应返回状态码 200
    并且 自动同步开关应为 false
    并且 再次查询同步状态时自动同步开关应为 false