# language: zh-CN
# 契约来源（源仓 backend_web / main）：
#   src/main/java/com/lambdatest/app/controller/MetadataController.java
#   src/main/java/com/lambdatest/app/service/MetadataAdminSupport.java
#   GET    /api/metadata?category=<category>      需登录；只返回 status=active，字段 id/category/itemName/itemValue/itemDesc
#   GET    /api/metadata/admin?page&size&keyword  sysadmin；返回 {content,total,page,size}，keyword 模糊匹配 category/itemname/itemvalue/itemdesc
#   POST   /api/metadata/admin                    sysadmin；body{category,itemName,itemValue,itemDesc,status}，200 + 落库对象，status 缺省 active
#   PUT    /api/metadata/admin/{id}               sysadmin；200 + 更新后对象；不存在 404
#   DELETE /api/metadata/admin/{id}               sysadmin；204（硬删）；不存在 404
#   鉴权：请求头 satoken = 登录返回的 access_token；写接口仅 sysadmin（链内 AuthHelper.requireRole 校验）
# 用例数据：分类名带随机后缀，场景结束由步骤清理，可重复执行；不依赖环境里既有字典数据。
@api
@metadata
功能: 元数据字典管理端（按分类读取与 sysadmin 增删改）

  场景: 按分类读取字典项用于下拉与标签候选
    假设 我用管理员令牌连接元数据字典管理接口
    并且 我在一个随机字典分类下准备 2 个启用中的字典项和 1 个停用的字典项
    当 我按该分类查询字典项
    那么 接口响应状态码为 200
    并且 返回的字典项只包含该分类下启用中的 2 个项
    并且 每个字典项都带有 id、category、itemName、itemValue、itemDesc 字段
    并且 停用的字典项不会出现在下拉候选中

  场景: 管理员新增字典项后前端下拉可见
    假设 我用管理员令牌连接元数据字典管理接口
    并且 我使用一个随机字典分类
    当 我新增一个启用中的字典项
    那么 接口响应状态码为 200
    并且 新增结果中的分类、名称、值与状态与请求一致
    并且 按该分类查询字典项可以看到刚新增的项
    并且 管理端按名称搜索可以命中刚新增的项

  场景: 管理员编辑与删除字典项
    假设 我用管理员令牌连接元数据字典管理接口
    并且 我在随机字典分类下新增一个启用中的字典项
    当 我编辑该字典项的名称、值与描述
    那么 接口响应状态码为 200
    并且 编辑结果中的名称、值与描述已更新
    并且 按该分类查询字典项返回的是更新后的名称与值
    当 我删除该字典项
    那么 接口响应状态码为 204
    并且 按该分类查询字典项不再包含该字典项
    当 我再次删除该字典项
    那么 接口响应状态码为 404