# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/BddExecutionController.java
#   src/main/java/com/lambdatest/app/testexec/BddExecutionService.java
#   src/main/java/com/lambdatest/app/testexec/BddArtifactService.java
#   src/main/java/com/lambdatest/app/testexec/BddFailureAnalysisService.java
#
# 接口（统一前缀 /api/projects/{projectId}/bdd-tests/executions）：
#   POST /                                  创建执行 → 201，status=queued（立即）/ scheduled（定时）
#        body: {testCaseIds[], environmentId?, scheduledAt?,
#               captureScreenshot, captureVideo, captureTrace, captureFailedOnly}
#        空用例 → 422「请选择至少一个测试用例」；用例无 AI 测试代码来源 / 未推送 → 422；用例不存在 → 404
#   GET  /?testCaseId=                      执行列表 → 200 {items:[...]}（不含日志）
#   GET  /{id}                              执行详情 → 200，含 phase/totalCount/completedCount/
#                                           currentScenarioName/progressUpdatedAt/scenarios[]
#   POST /{id}/cancel                       取消 → 200，终态 canceled；已终态则原样返回
#   POST /{id}/rerun-failed                 只重跑失败场景 → 201 新 run；无失败场景 → 422「没有失败场景可重跑」
#   GET  /{id}/artifacts                    附件清单 → 200 {items:[{type:screenshot|video|trace,...}]}
#   GET  /{id}/artifacts/{artifactId}       下载：截图/视频 inline；trace 为 zip + attachment
#   POST /{id}/analyze                      AI 归因；缺 providerId → 422「请先在「模型设置」启用一个供应商」
#   POST /{id}/analyze/actions/issue        一键生成问题单（缺 scenarioIndex/analysis → 422）
#   POST /{id}/analyze/actions/fix-case     一键修复用例（缺 scenarioIndex/analysis → 422）
#   POST /{id}/analyze/actions/fix-code     一键修复测试代码（缺 analysis → 422）
#
# 所有用例数据（项目、用例 id、历史执行、供应商）均来自环境配置，场景内不含硬编码账号/令牌/数据。
功能: BDD 执行与失败处理
  作为 项目成员
  我希望 选择测试用例隔离执行 BDD 测试，跟踪进度、取消与失败重跑、下载场景附件
  也希望 对失败场景做 AI 归因，并一键产出待审核的问题单 / 用例修改 / 测试代码修改
  以便 快速定位失败原因并推进修复

  场景: 选择测试用例启动 BDD 执行并配置截图、视频与 Trace 采集
    假设 项目内已存在可执行的 BDD 测试用例
    当我选择项目内的测试用例并开启截图、视频与 Trace 采集后启动执行
    那么 执行创建应返回 201 且状态为排队中
    并且 执行详情中的已选场景与所选测试用例一致

  场景: 按指定时间定时执行 BDD 测试
    假设 项目内已存在可执行的 BDD 测试用例
    当我把执行时间设置为 10 分钟之后并启动执行
    那么 执行创建应返回 201 且状态为已定时
    并且 定时执行记录的定时时间与请求一致

  场景: 查看执行列表、详情、进度与场景级结果
    假设 项目内已存在可执行的 BDD 测试用例
    当我用所选测试用例启动一次默认执行
    那么 执行列表应返回 200 且包含刚创建的执行记录
    并且 执行详情应返回 200 并包含进度字段与场景级结果

  场景: 取消执行中的 BDD 运行
    假设 项目内已存在可执行的 BDD 测试用例
    当我用所选测试用例启动一次默认执行
    当我取消刚创建的执行记录
    那么 取消应返回 200 且状态为已取消
    并且 该执行记录应已有结束时间

  场景: 只重跑失败场景并生成新的执行记录
    假设 项目内已存在一次包含失败场景的历史执行
    当我基于该历史执行只重跑失败场景
    那么 重跑应返回 201 且生成新的执行记录
    并且 新执行记录的已选场景只包含失败场景

  场景: 没有失败场景的执行不允许失败重跑
    假设 项目内已存在可执行的 BDD 测试用例
    当我把执行时间设置为 30 分钟之后并启动执行
    当我基于刚创建的定时执行重跑失败场景
    那么 接口应返回 422 并提示包含 "没有失败场景可重跑"

  场景: 下载场景截图、视频与 Trace 附件
    假设 项目内已存在一次采集了执行附件的执行记录
    当我查询该执行记录的附件清单
    那么 附件清单应返回 200 且包含场景与附件类型信息
    当我依次下载清单中的截图、视频与 Trace 附件
    那么 截图与视频附件应可内联下载且大小与清单一致
    并且 Trace 附件应以附件形式下载且内容类型为 zip

  场景: 对失败场景做 AI 归因分析并一键生成问题单、修复用例或修复代码
    当我在未指定模型供应商的情况下分析失败场景
    那么 接口应返回 422 并提示包含 "请先在「模型设置」启用一个供应商"
    当我在缺少场景下标的情况下请求一键生成问题单
    那么 接口应返回 422 并提示包含 "缺少场景下标"
    当我在缺少分析结果的情况下请求一键修复测试代码
    那么 接口应返回 422 并提示包含 "缺少分析结果"

  场景: 已配置模型时分析失败场景并一键生成待审核产物
    假设 项目内已存在一次包含失败场景的历史执行
    并且 测试环境已配置可用的模型供应商
    当我分析该失败场景
    那么 分析结果应返回 200 且结论结构合法
    当我基于分析结果执行一键生成动作
    那么 一键生成动作应产出待审核产物或给出可读的拒绝原因

  场景: 未登录与非法参数时无法启动执行
    当我用空的测试用例列表启动执行
    那么 接口应返回 422 并提示包含 "请选择至少一个测试用例"
    当我不携带令牌查询执行记录列表
    那么 接口应返回状态码 401