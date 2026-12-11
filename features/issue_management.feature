# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/IssueController.java
#   src/main/java/com/lambdatest/app/service/IssueService.java
#   src/main/java/com/lambdatest/app/entitytag/EntityTagService.java
#   测试仓契约文件：openapi/backend_web.yaml（tags: issues）
# 关键契约：
#   POST /api/issues            201；issue_no 由服务端生成 DTS-YYYYMMDD-NNNNN；reporterId 为空时兜底为当前登录用户
#   GET  /api/issues            服务端分页 {content,total,page,size}；支持 status/severity/priority/owner/testOwner/fixVersion/tags
#                               owner = 责任人或测试责任人任一命中；tags 多值取交集（严格 AND）
#   PUT  /api/issues/{id}       编辑（标题必填）；DELETE /api/issues/{id} 软删（deleted=true）
#   GET  /api/issues/by-no/{no} 非项目成员与不存在统一 404（不泄露存在性）
#   GET/POST /api/issues/{id}/comments  评论旧→新；回复用 parentId 关联父评论
#   PUT  /api/issues/{id}/tags  整体覆盖，只接受字典 issue_tag 里的值，非字典值忽略
#   GET  /api/issues 与详情按 CveFinding 关联补 securityFindingId / cveId / vulnerabilityId
# 依赖环境变量（由「环境管理」提供，代码内不写默认值）：
#   API_BASE_URL（或 UI_BASE_URL）、API_USERNAME/API_PASSWORD（或 API_TOKEN）、可选 PROJECT_ID
@api
@issue
功能: 问题单管理与协作

  场景: 新建问题单自动生成问题单号并默认提出人为当前用户
    当 我在项目中新建一个问题单且不指定问题提出人
    那么 新建问题单返回的问题单号应符合 "DTS-YYYYMMDD-NNNNN" 格式
    并且 新建问题单的问题提出人应默认为当前登录用户
    并且 我可以按问题单号查到该问题单

  场景: 按状态、严重程度、优先级、责任人、测试责任人、修复版本与标签筛选问题单
    假设 我已创建一个高严重程度的待修复问题单与一个低严重程度的问题单
    当 我按状态、严重程度、优先级、责任人、测试责任人、修复版本与标签筛选问题单
    那么 每个筛选结果都应只包含满足该筛选条件的问题单
    并且 按状态、严重程度、优先级与修复版本筛选应只命中对应问题单
    并且 按责任人筛选应同时命中责任人或测试责任人
    并且 按测试责任人筛选应只命中测试责任人为该用户的问题单
    并且 按标签取交集筛选时不存在标签应返回空页

  场景: 编辑问题单并软删除后不再出现在列表
    假设 我在项目中新建了一个待编辑的问题单
    当 我修改该问题单的标题与状态
    那么 问题单详情应返回修改后的标题与状态
    当 我删除该问题单
    那么 按问题单号查询应返回不存在
    并且 问题单列表应不再包含该问题单

  场景: 在问题单评论区发表评论与回复并按时间查看
    假设 我在项目中新建了一个问题单用于评论
    当 我在该问题单下发表一条评论并回复该评论
    那么 评论列表应按时间从旧到新排列
    并且 回复应关联到被回复的评论
    并且 评论内容应与发表时一致

  场景: 为问题单覆盖标签且非字典标签被忽略
    假设 项目字典中存在可用的问题单标签
    并且 我在项目中新建了一个用于打标签的问题单
    当 我用字典标签与一个非字典标签覆盖该问题单的标签
    那么 该问题单的标签只包含字典内的标签
    当 我用只含非字典标签的列表再次覆盖该问题单的标签
    那么 该问题单不再有任何标签

  场景: 问题单展示关联的安全发现与 CVE 信息
    假设 项目中存在一个由安全扫描发现生成的问题单
    当 我查看该问题单在列表与详情中的安全发现信息
    那么 问题单应展示关联的安全发现 id 与 CVE 编号
    并且 列表与详情中的安全发现信息应保持一致
    并且 未关联安全发现的问题单不应展示 CVE 信息

  场景: 非成员通过问题单编号访问时返回不存在
    假设 我在项目中新建了一个用于越权校验的问题单
    并且 我注册了一个不属于该项目的用户
    当 该非成员用户按问题单编号访问该问题单
    那么 接口返回状态码 404