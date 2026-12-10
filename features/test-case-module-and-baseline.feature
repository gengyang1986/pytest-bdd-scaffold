# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/TestModuleController.java
#     POST   /api/test-modules          新建目录 {projectId,name,parentId?}；同项目同父目录按名称复用（复用同样返回 201）
#     PUT    /api/test-modules/{id}     重命名 {name}；path = 父 path + "/" + name，并重写整棵子树 path；同级同名（排除自身）→ 409
#     DELETE /api/test-modules/{id}     级联软删目录 + 子目录 + 其下用例 → {id,name,deletedModules,deletedCases,message}
#   src/main/java/com/lambdatest/app/controller/BaselineController.java
#     POST /api/projects/{projectId}/baselines  {name,version?,caseIds?} → 201
#          caseIds 非空 = 快照这批用例（当前筛选结果，保持给定顺序）；否则按 version 过滤（version 空 = 全部版本）
#     GET  /api/baselines/{id}/cases           快照用例（含 sourceCaseId / modulePath / version，按快照顺序返回）
#     POST /api/baselines/{id}/import          {version?} → {imported,skipped}，按「目录 + 标题」幂等去重
# 数据隔离：目录名 / 用例标题 / 版本号都带随机后缀，场景可重复执行；写入类接口需项目管理员权限。
@api
@testcase
@baseline
功能: 用例目录树与用例基线快照

  场景: 在用例目录树下新建目录且同名目录自动复用
    假设 我已登录并选定一个可写项目
    当 我在项目根目录下连续两次新建同名目录
    那么 两次新建都返回 201 且目录 id 相同
    并且 该目录的路径应为根路径加目录名
    并且 项目中该同名根目录只保留一条

  场景: 重命名目录同步更新子目录路径，同级重名时拒绝
    假设 我已登录并选定一个可写项目
    并且 我在项目根目录下创建了包含两级子目录的目录树
    当 我把该目录树重命名为新的随机名称
    那么 重命名后根目录的路径应为根路径加新名称
    并且 整棵子目录的路径应以新名称的路径为前缀
    当 我把另一个同级目录重命名为已存在的同名目录
    那么 重命名同级重名目录时接口响应状态码为 409
    并且 被拒绝的目录保持原来的名称与路径

  场景: 删除目录时连同子目录与其下用例一并删除
    假设 我已登录并选定一个可写项目
    并且 我在项目根目录下创建了带子目录和用例的目录树
    当 我删除该目录树的根目录
    那么 删除响应应报告删除的目录数与用例数不少于创建数量
    并且 被删除的目录不应再出现在目录列表中
    并且 被删除目录下的用例不应再出现在用例列表中

  场景: 按版本或当前筛选结果创建用例基线快照
    假设 我已登录并选定一个可写项目
    并且 我在随机版本下创建了两条用例
    当 我按该版本创建基线快照
    那么 基线快照的用例数应为 2
    并且 基线快照包含该版本下的这两条用例
    当 我按这两条用例的 id 作为当前筛选结果创建基线快照
    那么 按用例 id 创建的快照用例数应为 2
    并且 快照中的用例顺序应与给定的 id 顺序一致

  场景: 从基线导入用例到当前项目并返回导入与跳过数量
    假设 我已登录并选定一个可写项目
    并且 我已用随机目录下的两条用例创建基线快照
    当 我从该基线导入用例到当前项目
    那么 首次导入应返回 imported=2 且 skipped=0
    并且 导入的用例应出现在当前项目的用例列表中
    当 我再次从同一基线导入用例
    那么 再次导入应返回 imported=0 且 skipped=2