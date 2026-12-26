# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/TestProjectController.java
#     GET    /api/test-projects                                    项目列表（sysadmin 全部 / 其他用户仅自己参与的项目）
#     GET    /api/test-projects/mine                               我参与的项目（排除 archived）
#     GET    /api/test-projects/{id}                               项目详情；非成员 → 404（不泄露存在性）
#     POST   /api/test-projects                                    创建项目（创建者自动成为项目成员 + 项目级 admin；填写的版本号同步建 project_versions，status=unreleased、sort=0）
#     GET    /api/test-projects/{id}/members                       成员列表（系统级角色 + 该项目项目级角色）；非成员 → 200 []
#     POST   /api/test-projects/{id}/members                       添加成员（仅项目管理员；非成员 → 404，成员非管理员 → 403）
#     PUT    /api/test-projects/{id}/members/{userId}/roles        覆盖式修改项目级角色（忽略 sysadmin 与未知角色；会把项目级 admin 数量降为 0 → 422）
#     DELETE /api/test-projects/{id}/members/{userId}              移除成员（移除最后一名项目级 admin / 系统级 sysadmin → 422）
#     GET    /api/test-projects/{id}/project-role-names            项目级角色候选（排除系统级 sysadmin）
#     POST   /api/test-projects/{id}/join-request                  提交加入申请
#     GET    /api/test-projects/join-requests/pending              待审批加入申请（仅返回自己以项目级 admin 管理的项目）
#     POST   /api/test-projects/join-request/{requestId}/approve   批准加入申请（仅项目管理员；批准即授予项目级 reader）
#   src/main/java/com/lambdatest/app/controller/ProjectVersionController.java
#     GET/POST   /api/projects/{projectId}/versions                  版本列表 / 新增（仅项目管理员；成员非管理员 → 403，非成员 → 404）
#     PUT/DELETE /api/projects/{projectId}/versions/{versionId}      编辑 / 删除（仅项目管理员）
#   src/main/java/com/lambdatest/app/repo/RepoAccessGuard.java           成员 404 / 非管理员 403 鉴权口径
#   src/main/java/com/lambdatest/app/service/ProjectVersionService.java  版本默认状态 unreleased，(project_id, name) 唯一
# 认证：POST /api/auth/register、POST /api/auth/login 为 application/x-protobuf，其余为 JSON；令牌放 satoken 请求头。
# 用例不依赖环境中已有账号/项目：每个场景自注册随机账号、自建项目，可重复执行。
@api
@project

功能: 项目成员与项目版本管理

  场景: 查看我参与的项目列表与项目详情
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    当 我查询我参与的项目列表与该项目详情
    那么 项目列表中应包含我创建的项目
    并且 项目详情中的名称、代码与版本应与创建时一致
    并且 项目详情应带有非空的项目编号与 active 状态

  场景: 新建项目的版本号自动同步为项目版本
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    当 我查询该项目的项目版本列表
    那么 版本列表中应包含创建项目时填写的版本
    并且 该初始版本的状态为 unreleased 且排序值为 0

  场景: 项目管理员新增_编辑与删除项目版本
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    当 我以项目管理员身份新增一个版本
    那么 版本列表应包含该版本且状态为 unreleased
    当 我更新该版本的名称与状态
    那么 更新响应中的名称与状态应为新值
    并且 版本列表中该版本也已更新
    当 我删除该版本
    那么 版本列表中不再包含该版本

  场景: 非项目管理员不能新增项目版本
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    并且 该项目已有一名只读角色的成员
    当 该只读成员尝试新增项目版本
    那么 接口返回 403 且该版本未被创建

  场景: 管理项目成员及其项目角色
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    并且 我已注册并登录另一个普通用户
    当 项目管理员把该用户加入项目并授予 reader 角色
    那么 成员列表应包含该用户且角色包含 reader
    当 项目管理员把该用户的角色改为 manager
    那么 修改响应中的角色列表应只包含 manager
    并且 成员列表中该用户的角色应更新为 manager
    当 项目管理员把该用户从项目移除
    那么 成员列表中不再包含该用户

  场景: 修改成员角色时忽略系统级角色名与未知角色
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    并且 我已注册并登录另一个普通用户
    并且 项目管理员已把该用户加入项目并授予 reader 角色
    当 项目管理员把该用户的角色改为 manager 并附带 sysadmin 与未知角色名
    那么 修改响应中的角色列表不应包含 sysadmin 与未知角色
    并且 成员列表中该用户的角色应只包含 manager

  场景: 项目角色候选列表不含系统级角色
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    当 管理员查询该项目的项目级角色候选
    那么 角色候选中应包含 admin 与 manager 且不含 sysadmin

  场景: 项目至少保留一名项目级管理员
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    当 项目管理员把自己在该项目的角色改为 reader
    那么 接口返回 422 且提示项目至少需要一名管理员

  场景: 移除最后一名项目级管理员被拒绝
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    当 项目管理员尝试把自己从项目移除
    那么 移除成员接口返回 422 且提示项目至少需要一名管理员
    并且 成员列表中仍包含该管理员

  场景: 加入申请批准后成员获得只读角色
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    并且 我已注册并登录一个尚未加入该项目的申请人
    并且 该申请人已提交加入该项目的申请
    当 项目管理员查询待审批的加入申请
    那么 待审批列表中应包含该申请且状态为 pending
    当 项目管理员批准该加入申请
    那么 批准后成员列表应包含该申请人且角色包含 reader

  场景: 非项目管理员不能审批加入申请
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    并且 该项目已有一名只读角色的成员
    并且 我已注册并登录一个尚未加入该项目的申请人
    并且 该申请人已提交加入该项目的申请
    当 该只读成员尝试批准该加入申请
    那么 审批接口返回 403 且该申请仍为待审批
    并且 成员列表中不包含该申请人

  场景: 非项目成员访问项目数据时返回不存在而不泄露项目存在性
    假设 我已注册并登录一个新的项目管理员账号
    并且 我用该账号创建了一个测试项目
    并且 我已注册并登录一个与该账号无关的非成员用户
    当 非成员用户尝试访问该项目的详情、成员列表、加人接口与版本接口
    那么 项目详情接口返回 404 且响应体为空
    并且 成员列表接口返回 200 且为空列表
    并且 加人接口返回 404
    并且 非成员新增项目版本应返回 404
    并且 非成员用户的「我参与的项目」列表中不含该项目