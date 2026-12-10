# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/SecurityScanController.java
#     GET  /api/projects/{projectId}/security/summary                       项目成员
#     GET  /api/projects/{projectId}/security/findings                      项目成员（repoId/severity/status/verdict/q/page/size）
#     GET  /api/projects/{projectId}/security/findings/{id}                 项目成员
#     GET  /api/projects/{projectId}/security/scan-options                  项目成员（role=source 且 status=ready 的仓库 + 分支）
#     POST /api/projects/{projectId}/security/scan                          项目管理员/项目经理（body: repoId、ref）
#     POST /api/projects/{projectId}/security/findings/{id}/review          项目管理员/项目经理
#     PUT  /api/projects/{projectId}/security/findings/{id}/status          项目管理员/项目经理（body: status）
#     POST /api/projects/{projectId}/security/findings/{id}/ignore|restore|issue
#     GET  /api/projects/{projectId}/security/runs、/runs/{id}?since=N
#     POST /api/projects/{projectId}/security/runs/{id}/stop
#   src/main/java/com/lambdatest/app/security/SecurityFindingService.java
#     安全发现状态：candidate/reviewing/affected/not_affected/needs_review/suppressed/resolved
#     resolved 记录 resolvedAt，离开 resolved 清空；忽略=suppressed；恢复=affected(aiVerdict=affected)否则 candidate
#   src/main/java/com/lambdatest/app/repo/RepoAccessGuard.java
#     非项目成员 → 404（不泄露存在性）；成员但非 admin/manager → 403「需要项目管理员或项目经理权限」
# 环境变量（在「环境管理」配置，不在代码里写默认值）：API_BASE_URL、PROJECT_ID，
#   ADMIN_TOKEN 或 ADMIN_USERNAME/ADMIN_PASSWORD，MEMBER_TOKEN 或 MEMBER_USERNAME/MEMBER_PASSWORD（仅有项目成员角色）；
#   可选 SECURITY_SCAN_REPO_NAME / SECURITY_SCAN_REF / SECURITY_FINDING_ID 用于指定数据
@api
@security
功能: 项目级安全扫描
  作为 项目管理员
  我希望 触发依赖漏洞扫描并复核、跟踪安全发现
  以便 让依赖漏洞有据可查地闭环到问题单

  场景: 对指定仓库或分支启动安全扫描
    假设 我以项目管理员身份登录安全扫描接口
    并且 项目存在可扫描的源码仓与分支
    当 我对指定仓库或分支发起安全扫描
    那么 接口响应状态码为 200
    并且 扫描响应返回本次创建的扫描运行记录

  场景: 查看安全扫描概览与最新扫描运行信息
    假设 我以项目管理员身份登录安全扫描接口
    当 我查看安全扫描概览
    那么 接口响应状态码为 200
    并且 概览应包含按严重程度的统计与最新扫描运行信息

  场景: 按严重程度、状态、复核结论与关键词筛选安全发现项
    假设 我以项目管理员身份登录安全扫描接口
    并且 项目已存在至少一条安全发现
    当 我按该发现的严重程度、状态、复核结论与关键词组合筛选安全发现
    那么 接口响应状态码为 200
    并且 返回结果都符合筛选条件且包含该发现

  场景: 复核安全发现并手动修改状态
    假设 我以项目管理员身份登录安全扫描接口
    并且 项目已存在至少一条安全发现
    当 我对该安全发现触发 AI 复核
    那么 复核结果应为已记录的 AI 结论或符合契约的拒绝提示
    当 我把该安全发现状态手动改为 "resolved"
    那么 接口响应状态码为 200
    并且 修改后的状态为 "resolved" 且已记录解决时间
    当 我把该安全发现状态手动改为 "affected"
    那么 接口响应状态码为 200
    并且 修改后的状态为 "affected" 且未记录解决时间
    当 我把该安全发现状态手动改为 "not_a_valid_status"
    那么 接口响应状态码为 400
    并且 响应错误提示包含 "不支持的安全发现状态"

  场景: 忽略与恢复安全发现项
    假设 我以项目管理员身份登录安全扫描接口
    并且 项目已存在至少一条安全发现
    当 我忽略该安全发现
    那么 接口响应状态码为 200
    并且 该安全发现状态为 "suppressed"
    当 我恢复该安全发现
    那么 接口响应状态码为 200
    并且 该安全发现状态为恢复后的预期状态

  场景: 把安全发现一键转为问题单并关联问题单号
    假设 我以项目管理员身份登录安全扫描接口
    并且 项目已存在未关联问题单的安全发现
    当 我把该安全发现转为问题单
    那么 接口响应状态码为 200
    并且 响应返回的问题单号非空且写回安全发现
    当 我再次把该安全发现转为问题单
    那么 接口响应状态码为 400
    并且 响应错误提示包含 "该发现已关联问题单"

  场景: 查看扫描运行历史、日志增量并停止扫描
    假设 我以项目管理员身份登录安全扫描接口
    并且 项目已有扫描运行记录
    当 我查看扫描运行历史
    那么 接口响应状态码为 200
    并且 运行历史按 id 倒序分页返回
    当 我按偏移量增量拉取该运行的日志
    那么 接口响应状态码为 200
    并且 增量日志与全量日志偏移一致
    当 我停止该扫描运行
    那么 接口响应状态码为 200
    并且 该扫描运行状态为已停止或保持终态

  场景: 非项目管理员执行扫描或复核时被拒绝
    假设 我以项目管理员身份登录安全扫描接口
    并且 项目存在可扫描的源码仓与分支
    并且 项目已存在至少一条安全发现
    当 我以仅有项目成员身份的账号发起安全扫描
    那么 接口响应状态码为 403
    并且 响应错误提示包含 "需要项目管理员或项目经理权限"
    当 我以仅有项目成员身份的账号复核该安全发现
    那么 接口响应状态码为 403
    并且 响应错误提示包含 "需要项目管理员或项目经理权限"