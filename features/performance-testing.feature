# language: zh-CN
# 契约来源（源仓 backend_web @ main）：
#   src/main/java/com/lambdatest/app/controller/PerfScriptController.java
#     POST /api/perf-scripts          保存时 IR 校验失败整体拒绝 → 400 {"error":"脚本校验失败: …"}
#     PUT  /api/perf-scripts/{id}     仅改 name 时复用已存 IR；返回校验状态 validateStatus
#     GET  /api/perf-scripts/{id}     详情返回 irJson / validateStatus / validateErrors
#     POST /api/perf-scripts/validate 保存前即时校验 → 200 {valid, errors}
#   src/main/java/com/lambdatest/app/perf/ir/IrValidator.java
#     错误文案：节点[x] 缺少必填属性: url / 闭环负载 vus 必须为正整数 / 开环负载 stages 不能为空 …
#   src/main/java/com/lambdatest/app/controller/PerformanceTestController.java
#     POST /api/performance-tests     body 含 name/projectId/scriptId/testType/concurrency/durationSeconds
#                                     scheduledAt 非空 → status=scheduled，否则默认 ready
#     GET  /api/performance-tests/{id} / PUT /api/performance-tests/{id}
#   src/main/java/com/lambdatest/app/controller/PerfRunController.java
#     POST /api/perf-runs?scriptId=&taskId=  → 201，状态机 pending → running → (finished|failed|stopped|aborted)
#     POST /api/perf-runs/{id}/stop          → 200（优雅停止；排队中则取消为 aborted）
#     DELETE /api/perf-runs/{id}             → 执行中 409 {"error":"执行中的 run 不能删除"}；终态 204
#     GET  /api/perf-runs?projectId=         → 执行记录列表
#     GET  /api/perf-runs/{id}/series?step=&after=
#          step 越界 → 400 {"error":"step 取值范围 1-3600 秒"}；after 非法 → 400 {"error":"after 时间格式不正确"}
#          step>1 按「距 run 起点的时间桶」降采样，每桶取一行
#   src/main/java/com/lambdatest/app/controller/PerfDownloadController.java
#     GET /api/perf-runs/{id}/report     汇总 JSON（run 元信息 + totalCount/errorCount/errorRate/p50..p999
#                                        + seriesCount/peakRps/durationSeconds + scriptName/load）
#     GET /api/perf-runs/{id}/report.csv 附件 CSV，首行 "# 压测汇总报告 Run #<id>"，含 "秒级序列: ts,rps,…"
#     GET /api/perf-runs/{id}/details.csv 流式 CSV（表头 id,ts,workerId,vuId,…）；明细已清理 → 410 提示
#   实时指标帧：src/main/java/com/lambdatest/app/ws/PerfRunWebSocketHandler.java
#     /ws/perf/runs/{runId} 每秒一帧，字段与 perf_series 落库行同源；本 feature 用同源口径的
#     GET /api/perf-runs/{id}/series 校验秒级指标（运行期轮询）与时间桶降采样结果。
#   鉴权：Sa-Token 请求头 satoken（openapi/backend_web.yaml securityScheme）；所有接口均 @SaCheckLogin，
#   run 级接口再按项目归属校验（非项目成员 403）。
#   说明：baseUrl / 登录令牌 / 目标地址 / 项目均从环境管理读取，用例不写死地址、账号与 Token。
功能: 性能测试（压测）脚本、执行与结果

  背景:
    假设 我已登录并选定一个可用于压测的项目

  场景: 创建与编辑压测脚本并通过 IR 结构校验
    当 我提交一个只含单个 HTTP 请求节点与闭环负载的压测脚本
    那么 脚本创建成功且校验状态为 valid
    并且 脚本详情中的 IR 节点与负载配置可读回
    当 我把该脚本重命名为新的名称并保持 IR 不变
    那么 脚本详情中的名称已更新且 IR 仍然通过校验

  场景: IR 结构不合法时保存被拒绝并提示原因
    假设 我准备了一个缺少请求地址且负载并发数非法的 IR
    当 我保存该压测脚本
    那么 接口返回 400 且错误信息包含「脚本校验失败」
    并且 错误信息指明缺少必填属性与非法并发数
    当 我用同一 IR 调用保存前校验接口
    那么 校验结果为不合法并列出同样的错误原因

  场景: 创建性能任务并绑定脚本与执行计划
    假设 我已有一个校验通过的压测脚本
    当 我创建一个绑定该脚本并指定并发数与持续时间的性能任务
    那么 任务创建成功且状态为 ready
    并且 任务详情返回绑定的脚本与执行计划
    当 我把该任务的执行计划改为定时执行
    那么 任务状态变为 scheduled 且定时时间与提交一致

  场景: 启动压测执行并查看运行状态
    假设 我已有一个校验通过且目标可达的压测脚本
    当 我启动该脚本的压测执行
    那么 执行记录创建成功且状态处于未终态
    并且 按项目查询执行列表能查到该执行记录
    当 我持续查询该执行的运行状态直到结束
    那么 执行状态落在终态集合中且结束时间不为空
    并且 执行汇总包含总请求数与分位数

  场景: 优雅停止执行中的压测
    假设 我已启动一条持续较长时间的压测执行并确认其为 running 状态
    当 我请求优雅停止该压测执行
    那么 停止请求返回 200
    并且 执行最终进入已停止终态且结束时间不为空

  场景: 删除压测执行记录，执行中的记录不允许删除
    假设 我已启动一条持续较长时间的压测执行并确认其处于执行中
    当 我删除这条执行中的压测记录
    那么 接口返回 409 且提示执行中的记录不能删除
    当 我停止该执行并等待其进入终态
    当 我再次删除这条已结束的压测记录
    那么 删除成功且再次查询该记录返回 404

  场景: 查看实时监控指标与历史回放的秒级序列与降采样结果
    假设 我已启动一条会产生秒级指标的压测执行
    当 我在执行过程中持续查询该执行的秒级指标序列
    那么 执行期间即可看到非空的秒级指标点且字段完整
    当 我等到执行结束再以 5 秒时间桶回放同一执行的历史序列
    那么 降采样后的点数不多于秒级点数且仍保留指标字段
    当 我用非法的 step 与非法的时间游标查询序列
    那么 接口返回 400 并提示取值范围与时间格式错误

  场景: 查看压测结果汇总并下载结果文件
    假设 我已跑完一条会产生秒级指标的压测执行
    当 我查询该执行的压测结果汇总
    那么 汇总包含总请求数、错误率与分位数
    并且 汇总中携带按秒的序列摘要
    当 我下载该执行的汇总报告与明细结果文件
    那么 汇总报告以附件形式返回且内容包含压测汇总标题
    并且 明细文件返回 CSV 表头或在保留期外返回 410 提示