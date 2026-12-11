# language: zh-CN
# 契约来源（源仓 backend_web @ main）
#   proto/testcase.proto（TestPlan / TestPlanCase / TestExecution / TestExecutionAttachment）
#   src/main/java/com/lambdatest/app/controller/TestPlanController.java
#     POST   /api/test-plans         201；status 缺省 draft；cases[] 按提交顺序写 sort_order=0..n-1
#     GET    /api/test-plans/{id}    200 + cases；软删（deleted=true）后 404
#     PUT    /api/test-plans/{id}    覆盖 name/description/status，不动关联用例
#     DELETE /api/test-plans/{id}    软删；已删除的计划再删 404
#     ⚠️ 该控制器出入参是 application/x-protobuf（config/ProtobufConfig + ProtobufMessageDecoder/Encoder）
#   src/main/java/com/lambdatest/app/controller/TestCaseController.java（JSON）
#     POST /api/test-cases/{id}/executions                            201；PASSED/FAILED/BLOCKED 自动写 executed_at
#     GET  /api/test-cases/{id}/executions                            执行历史（最新在前，含 attachments[].downloadUrl）
#     POST /api/test-cases/{id}/executions/{executionId}/attachments  multipart，字段名 files
#   src/main/java/com/lambdatest/app/controller/TestExecutionController.java（JSON）
#     POST /api/test-executions/execute-on-device  {deviceId,caseId} → 200 {executionId,message,status:"running"}
#     GET  /api/test-executions/{id}               返回 TestExecution（protobuf）
#   src/main/java/com/lambdatest/app/controller/ExecutionAttachmentController.java
#     GET /api/execution-attachments/{attachmentId}/download  Content-Disposition: attachment；附件不存在 404
# 依赖的环境变量：BASE_URL / API_TOKEN（satoken 头）/ TEST_PROJECT_ID；
# 用例、计划、执行记录、附件都在运行时新建（随机标题），可重复执行，不依赖既有数据。
@api
@test-plan
@execution
功能: 测试计划与用例执行

  场景: 创建测试计划并关联多个测试用例
    假设 当前项目下存在两条可被测试计划关联的测试用例
    当 我用这两条用例创建一个测试计划
    那么 测试计划应创建成功并默认为草稿状态
    并且 计划的关联用例应与创建时提交的用例一致

  场景: 编辑与删除测试计划后关联用例同步失效
    假设 已存在一个关联了两条用例的测试计划
    当 我修改该测试计划的名称与状态
    那么 计划详情应返回更新后的名称与状态
    并且 该计划的关联用例不应被编辑清空
    当 我删除该测试计划
    那么 已删除计划的详情接口应返回 404
    并且 重复删除该测试计划应返回 404

  场景: 记录用例执行结果并自动标记执行时间
    假设 当前项目下存在一条测试用例
    当 我为该用例提交通过的执行结果
    那么 接口应返回 201 且执行状态为 PASSED
    并且 执行记录应自动写入执行时间
    并且 该用例的执行历史中能查到这条执行记录

  场景: 把用例下发到真机设备执行并返回执行中状态
    假设 当前项目下存在一条测试用例
    并且 环境中有可下发执行的在线真机设备
    当 我把该用例下发到该设备执行
    那么 接口应返回新建的执行记录编号与执行中状态
    并且 该执行记录在服务端状态为 running

  场景: 下载执行记录中的附件
    假设 当前项目下存在一条带附件的用例执行记录
    当 我下载该附件
    那么 下载应返回 200 且文件名与上传时一致
    并且 下载内容应与上传内容完全一致
    并且 下载不存在的附件应返回 404