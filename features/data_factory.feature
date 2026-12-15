# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/DataFactoryController.java
#   src/main/java/com/lambdatest/app/datafactory/DataFactoryService.java
#   src/main/java/com/lambdatest/app/apitest/ApiTestEnvService.java（环境 ↔ 数据工厂关联）
# 接口（前缀 /api/projects/{projectId}/data-factories）：
#   POST   /                        → 201 {id,projectId,name,rowCount,columns,updatedAt}
#                                      body: {name, columns:[{name,type,secret,value,prefix,start,end,pad,suffix}]}
#                                      列 type 仅 fixed|sequence；多序列列需同起始/结束值；行数 = 序列区间长度
#   PUT    /{id}                    → 200，整体覆盖列定义并重建物化行
#   DELETE /{id}                    → 204；被环境引用 → 409 {error:"数据工厂已被 N 个环境引用，请先解除关联"}
#   GET    /{id}/rows?page&size     → 200 {factoryId,columns,rows,total,page,size}；size 上限 200，page 负数归 0
#   敏感列（secret=true）在 columns 中只回声明（不含 value），预览行取值为 "***"
#   列名非 [A-Za-z_][A-Za-z0-9_]* → 400 {error:"列名非法：..."}；工厂不存在 → 404
# 数据自造：随机账号 / 随机项目 / 随机列值，不依赖环境里已有数据，可重复执行。
@api
@data-factory
功能: 项目级数据工厂维护

  背景:
    假设 我已登录且以项目管理员身份准备好测试项目

  场景: 创建数据工厂并校验字段定义
    当我 提交一个包含固定列、序列列与敏感列的数据工厂定义
    那么 接口响应状态码为 201
    并且 返回的数据工厂名称与提交的名称一致
    并且 返回的列定义中固定列与带补零的序列列与提交的一致
    并且 返回的敏感列只声明类型不返回生成规则
    并且 返回的数据工厂行数按序列区间生成为 5
    并且 用响应中的数据工厂 ID 查询详情能得到同一份列定义
    并且 提交列名以数字开头的定义会被拒绝并提示 "列名非法"

  场景: 编辑与删除数据工厂，被引用时拒绝删除
    假设 我已创建一个包含固定列与序列列的数据工厂
    当我 把该数据工厂整体改为单列固定值定义
    那么 接口响应状态码为 200
    并且 该数据工厂的行数变为 1
    当 我把该数据工厂关联到一个新建的接口测试环境
    那么 接口响应状态码为 201
    当 我请求删除该数据工厂
    那么 接口响应状态码为 409
    并且 响应错误信息包含 "个环境引用"
    当 我解除环境关联后再次请求删除该数据工厂
    那么 删除响应状态码为 204
    并且 再次查询该数据工厂返回 404

  场景: 分页预览数据工厂生成的数据行
    假设 我创建了一个包含序列列与敏感列、序列区间为 1..5、补零宽度为 4 的数据工厂
    当我 以每页 2 行请求该数据工厂首页（page=0）的数据行
    那么 预览响应状态码为 200
    并且 预览响应的总行数为 5 且回显 page=0、size=2
    并且 首页返回 2 行且行号为 0、1，序列值为 "QA-0001" 与 "QA-0002"
    并且 敏感列的预览取值为掩码 "***"
    当我 以每页 2 行请求该数据工厂第 3 页（page=2）的数据行
    那么 第 3 页只返回 1 行且行号为 4，序列值为 "QA-0005"
    当我 以超出上限的每页条数（size=999）请求数据行
    那么 预览响应的每页条数被限制为 200