# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/UserController.java
#     GET    /api/users?page=&size=&q=  → {content,total,page,size}；q 模糊匹配用户名/邮箱，新建在前（id 倒序）
#     POST   /api/users                 → 201；仅 sysadmin；密码由后端加盐哈希，响应不含密码/盐
#     PUT    /api/users/{id}            → 200；password 留空 = 不修改密码；仅 sysadmin
#     DELETE /api/users/{id}            → 200；不存在 404；删自己 / 删最后一个 sysadmin 409；仅 sysadmin
#   src/main/java/com/lambdatest/app/controller/RoleController.java
#     GET    /api/roles                 → [{id,name}]
#   src/main/java/com/lambdatest/app/controller/TestController.java
#     GET    /api/test/role-list        → SaResult{code,msg,data:[角色名]}
#     GET    /api/test/permission-list  → SaResult{code,msg,data:[权限名]}
#   src/main/java/com/lambdatest/app/config/ApiLoginFilter.java
#     除 /api/auth/** 外所有 /api/** 都要求登录态：请求头 satoken
# 用例数据全部运行时随机生成或从真实列表反查，不依赖环境里既有的固定账号与数据。
@api
@user-admin
功能: 全局用户与角色管理
  作为系统管理员
  我需要按关键词分页查看全局用户，并新建、编辑、删除平台用户
  以便维护平台账号与角色权限信息

  场景: 按关键词检索全局用户并分页查看
    假设 我已登录并有权限读取全局用户列表
    当 我按页大小 5 请求第 0 页用户列表
    那么 用户列表响应应为服务端分页结构
    并且 该页用户按新建在前排列且互不重复
    当 我用列表中一个用户名的前缀作为关键词按同样页大小检索
    那么 检索结果应全部匹配该关键词
    并且 检索命中的总数不应超过全量用户总数

  场景: 新建、编辑与删除平台用户
    假设 我已使用具备 sysadmin 角色的登录态
    当 我创建一个用户名与邮箱都随机生成的临时用户
    那么 新建用户应返回 201 且回显用户名与邮箱
    并且 新建用户响应不应包含密码
    当 我把该临时用户的邮箱改为另一个随机邮箱且密码留空
    那么 编辑后该用户的用户名不变而邮箱已更新
    当 我删除该临时用户
    那么 该用户已从全局用户中删除
    并且 再次删除同一用户应返回 404

  场景: 查看角色列表与角色权限清单
    当 我请求平台角色列表
    那么 角色列表应为非空数组且每项包含 id 与名称并互不重复
    当 我请求当前登录用户的角色清单与权限清单
    那么 角色清单与权限清单响应应为成功结构且数据为列表
    并且 当前登录用户的系统角色应都能在平台角色列表中找到