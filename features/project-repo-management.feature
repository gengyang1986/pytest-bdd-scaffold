# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/ProjectRepoController.java
#   src/main/java/com/lambdatest/app/repo/ProjectRepoService.java / RepoAccessGuard.java / JgitCloneService.java
#   openspec/specs/project-repo/spec.md
# 接口与语义：
#   GET    /api/projects/{projectId}/repos           项目成员可读（非成员 404，不泄露存在性）
#   POST   /api/projects/{projectId}/repos           项目管理员（admin/sysadmin）；201；创建成功后自动触发首次 clone
#   PUT    /api/projects/{projectId}/repos/{repoId}  项目管理员；编辑 role / framework / pushBranch / aiPathPrefix
#   DELETE /api/projects/{projectId}/repos/{repoId}  项目管理员；204；软删并清理工作副本；普通成员 403
#   脱敏：任何响应都不含 credential/token/私钥明文；列表只回 hasCredential / hasToken / authUsername
# 鉴权：请求头 satoken: <access_token>；登录 POST /api/auth/login（application/x-protobuf）
# 环境变量（全部由环境管理提供，代码里不写默认地址/账号/密钥）：
#   UI_BASE_URL 或 BASE_URL / API_BASE_URL      被测服务地址
#   REPO_TEST_PROJECT_ID                        被测项目 id（必填）
#   REPO_ADMIN_USERNAME / REPO_ADMIN_PASSWORD   该项目管理员账号（必填）
#   REPO_MEMBER_USERNAME / REPO_MEMBER_PASSWORD 该项目普通成员（manager/reader，非 admin）
#   REPO_TEST_CLONE_URL                         通过白名单校验的 git 地址（可选，缺省复用项目内已有仓库 URL）
@api
@project_repo
Feature: 项目代码仓管理

  Scenario: 新增项目代码仓并自动触发首次克隆
    When 项目管理员在项目下新增一个源码代码仓
    Then 新增代码仓响应状态码为 201
    And 新增代码仓响应回显名称与地址且不含任何凭据字段
    And 代码仓在超时时间内离开待克隆状态并呈现克隆生命周期状态

  Scenario: 查看仓库列表时凭据只返回是否有密钥与用户名
    Given 项目管理员已新增一个使用 HTTPS 令牌认证的代码仓
    When 项目管理员查询项目的代码仓列表
    Then 列表响应状态码为 200
    And 列表中该代码仓暴露的凭据信息只有是否配置密钥与用户名
    And 列表响应中不出现凭据明文

  Scenario: 编辑仓库的角色、框架、推送分支与读取代码路径前缀
    Given 项目管理员已新增一个源码代码仓
    When 项目管理员把该代码仓编辑为测试仓并设置框架、推送分支与读取代码路径前缀
    Then 编辑响应状态码为 200
    And 编辑后的代码仓角色框架推送分支与路径前缀均已更新

  Scenario: 删除项目代码仓
    Given 项目管理员已新增一个源码代码仓
    When 项目管理员删除该代码仓
    Then 删除代码仓响应状态码为 204
    And 该代码仓不再出现在项目代码仓列表中

  Scenario: 删除非管理员操作被拒绝而成员可只读查看
    Given 项目管理员已新增一个源码代码仓
    And 项目存在一个非管理员的项目成员
    When 该非管理员成员查询项目代码仓列表并尝试删除该代码仓
    Then 该成员查询代码仓列表成功
    And 该成员删除代码仓被拒绝为 403
    And 该代码仓仍然可以通过项目管理员读到