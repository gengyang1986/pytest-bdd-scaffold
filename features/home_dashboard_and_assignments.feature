# language: zh-CN
# 契约来源（源仓 backend_web，main 分支）：
#   src/main/java/com/lambdatest/app/controller/HomeMetricsController.java
#     GET /api/home/metrics?projectId=&days=  → 200 {rangeDays, requirements, issues, executions, testCases, daily}
#       days 由服务端夹到 7..90（默认 30）；daily 按天补齐并以今天结尾；
#       非项目成员 / 项目不存在 → 404 且响应体为空（不泄露项目存在性）
#   src/main/java/com/lambdatest/app/controller/MyAssignmentsController.java
#     GET /api/my-assignments?kind=requirement|issue|testcase&projectId=&status=&page=&size=
#       → 200 {kind, content, total, allTotal, statusOptions, page, size}；默认 page=0/size=10
#   服务实现：home/HomeMetricsService.java、home/MyAssignmentsService.java、repo/RepoAccessGuard.java
# 环境变量：API_BASE_URL（或 UI_BASE_URL）、PROJECT_ID、QA_USERNAME、QA_PASSWORD（项目成员账号）
@api
@home
功能: 首页度量与分配给我的工作

  场景: 查看首页度量数据并按天数范围过滤
    假设 我已用项目成员账号登录首页接口
    当 我请求首页度量接口，天数范围为 7 天
    那么 首页接口响应状态码为 200
    并且 度量响应的天数范围应为 7 天，每日趋势正好 7 天且以今天结尾
    并且 度量响应应包含需求、问题单、执行与测试用例四组指标
    当 我请求首页度量接口，天数范围为 30 天
    那么 首页接口响应状态码为 200
    并且 度量响应的天数范围应为 30 天，每日趋势正好 30 天且以今天结尾

  场景: 查看分配给我的需求、问题单与测试用例并分页
    假设 我已用项目成员账号登录首页接口
    当 我依次按需求、问题单与测试用例请求分配给我的列表，页码 0，每页 10
    那么 三类列表的响应状态码均为 200
    并且 每类列表的类型、页码、每页条数与条目字段均符合契约
    当 我用每页 5 条请求需求列表的第 0 页与第 1 页
    那么 两页结果不应重复，且页码回显与请求一致

  场景: 非项目成员查看首页度量时返回不存在
    假设 我用一个不属于该项目的账号登录首页接口
    当 我用该账号请求首页度量接口，天数范围为 30 天
    那么 首页接口响应状态码为 404
    并且 首页度量的错误响应体应为空