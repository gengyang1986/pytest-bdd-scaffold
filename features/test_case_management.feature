# language: zh-CN
# 契约来源（源仓 backend_web，main）：
#   src/main/java/com/lambdatest/app/controller/TestCaseController.java
#     GET    /api/test-cases                 用例列表：projectId/version/priority/tag|tags/execStatus/executorId；
#                                            version 与 priority 可叠加；tags 多选取交集（严格 AND）；
#                                            execStatus=NONE 表示「没有任何执行记录」；executorId 按「最近一次执行」的
#                                            执行人过滤；review_status 为 pending_review / rejected 的用例不进正式列表
#     POST   /api/test-cases                 新建用例：code 为空时服务端按 TC-YYYYMMDD-NNNNN 生成；
#                                            priority 缺省 P1、status 缺省 draft、caseType 缺省 functional
#     GET    /api/test-cases/{id}            详情：steps 按 stepNumber 升序（stepType 缺省 manual）、evidence（AI 测试依据）
#                                            以及 aiSourceArtifactId / aiSourceFeaturePath / aiSourceRef 等 AI 来源字段
#     PUT    /api/test-cases/{id}            编辑：传 steps 时整体覆盖（先清空再重建并重排序号）
#     DELETE /api/test-cases/{id}            删除：清理 AI BDD 测试仓代码后软删，返回 deletedCases/changedFeatures/deletedFiles
#     GET    /api/test-cases/{id}/executions 执行历史：executedAt 倒序（最新在前），含 statusLabel/executorName/attachments
#     POST   /api/test-cases/{id}/executions 记录执行结果：status 取 metadata category=execution_status 字典
#     GET/PUT /api/test-cases/{id}/tags      用例标签：只接受 metadata category=case_tag 字典里的值
#   src/main/java/com/lambdatest/app/service/TestCaseService.java         取号（test_case_sequence）与默认值
#   src/main/java/com/lambdatest/app/service/TestCaseDeletionService.java  删除时按 AI 来源清理 feature / steps 文件
#   src/main/java/com/lambdatest/app/controller/AiWriteReviewController.java  GET /api/ai-review?kind=testcase&status=all
#   src/main/java/com/lambdatest/app/controller/MetadataController.java       GET /api/metadata?category=case_tag / execution_status
# 环境变量（由「环境管理」提供，用例里不写死地址/账号/项目）：API_BASE_URL、API_TOKEN(或 SATOKEN)、PROJECT_ID
# 用例只依赖自身随机数据，不依赖环境里既有的用例编号、标签或执行记录，可重复执行。

功能: 测试用例管理

  场景: 新建测试用例自动生成用例编号并保存步骤
    当 我在当前项目新建一条标题唯一且未指定编号的测试用例
    那么 新建响应的状态码为 201
    并且 新建用例的编号符合 TC-YYYYMMDD-NNNNN 格式
    并且 新建用例的优先级与状态为服务端默认值
    当 我为新建用例保存三条按顺序排列的测试步骤
    那么 用例详情中的步骤应按序号升序返回且内容与我提交的一致
    并且 用例详情中的步骤类型默认为手工步骤
    并且 本次准备的用例已被清理

  场景: 按版本、优先级、标签、执行状态与执行人筛选用例列表
    假设 我在当前项目准备三条版本与优先级互不相同的测试用例
    并且 我为其中一条用例标记了字典中的标签
    并且 我为该用例记录了一次执行结果
    当 我按版本与优先级同时筛选当前项目的用例列表
    那么 结果只包含该版本且该优先级的用例
    当 我按版本单独筛选当前项目的用例列表
    那么 结果包含该版本下不同优先级的用例
    当 我按标签筛选当前项目的用例列表
    那么 结果只包含命中该标签的用例
    当 我按执行状态 NONE 筛选当前项目的用例列表
    那么 结果不包含已有执行记录的用例而包含未执行的用例
    当 我按执行人筛选当前项目的用例列表
    那么 结果只包含最近一次执行人为该用户的用例
    并且 本次准备的用例已被清理

  场景: 编辑与删除测试用例并同步清理 AI 生成的测试仓代码
    假设 我在当前项目新建了一条带两条测试步骤的手工测试用例
    当 我把该用例的标题、优先级与步骤整体更新
    那么 用例详情返回更新后的标题与优先级
    并且 用例详情中的步骤被整体覆盖为新的两步
    当 我删除该用例
    那么 删除响应的状态码为 200
    并且 删除响应返回了用例数与测试仓代码清理统计
    并且 该手工用例不产生测试仓代码变更
    并且 该用例不再出现在项目用例列表中
    并且 再次查看该用例详情返回 404

  场景: 查看用例详情中的步骤、AI 测试依据与执行历史
    假设 我在当前项目新建了一条带两条测试步骤的测试用例
    并且 我为该用例记录了一次通过结果与一次失败结果
    当 我查看该用例详情
    那么 详情返回的步骤按序号升序排列
    并且 详情包含 AI 测试依据数组（手工用例为空数组）
    并且 详情包含 AI 来源关联字段
    当 我查看该用例的执行历史
    那么 执行历史最新在前且包含刚记录的执行
    并且 执行历史条目包含执行状态标签、执行人、执行时间与附件列表
    并且 本次准备的用例已被清理

  场景: AI 待审核或已驳回的用例不出现在正式用例列表
    假设 我在当前项目新建了一条正式测试用例
    当 我读取 AI 审核队列中的测试用例
    那么 审核队列中的待审核与已驳回用例都不出现在正式用例列表
    并且 我新建的正式用例出现在正式用例列表中
    并且 本次准备的用例已被清理