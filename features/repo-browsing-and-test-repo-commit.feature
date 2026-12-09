# 代码仓浏览与测试仓「上传即提交」
# 被测能力来自源仓 backend_web：
# - RepoBrowserController：GET /api/projects/{projectId}/repos/{repoId}/tree 与 /blob
#   （成员可读；tree 只返回直接子项，path 为相对路径；blob 返回 path/name/size/type/content）
# - RepoFileCommitController：POST /api/projects/{projectId}/repos/{repoId}/commits（multipart）
#   上传即提交到测试仓的推送分支；命中 CodeEgressGuard 敏感文件名且未确认时只返回确认清单、不提交；
#   role 不是 test 的仓库直接返回 400「目标仓库不是测试代码仓（role=test）」

Feature: 代码仓浏览与测试仓上传即提交

  Scenario: 浏览仓库目录树并查看文件内容
    Given 我已登录且目标项目存在一个就绪的非测试仓
    When 我请求该仓库根目录的目录树
    Then 目录树响应应返回结构完整的直接子项列表
    When 我读取目录树中找到的第一个文件内容
    Then 文件内容响应应包含可渲染的文本或二进制标识

  Scenario: 上传文件即提交到测试仓推送分支
    Given 我已登录且目标项目存在一个就绪的测试仓
    When 我用唯一的相对路径向该测试仓上传一个文本文件且不声明敏感确认
    Then 提交响应应标记提交成功并返回推送分支
    And 该文件应出现在推送分支的目录树中

  Scenario: 上传命中敏感文件名的文件时先返回确认清单不提交
    Given 我已登录且目标项目存在一个就绪的测试仓
    When 我用唯一路径向该测试仓上传命中敏感文件名的文件且不声明敏感确认
    Then 提交响应应要求确认并列出命中的敏感文件路径
    And 这些敏感文件不应出现在推送分支中

  Scenario: 确认后提交敏感文件成功
    Given 我已登录且目标项目存在一个就绪的测试仓
    When 我上传命中敏感文件名的文件并声明敏感确认
    Then 提交响应应标记提交成功并返回推送分支
    And 该文件应出现在推送分支的目录树中

  Scenario: 向非测试仓提交文件被拒绝
    Given 我已登录且目标项目存在一个就绪的非测试仓
    When 我向该非测试仓上传一个文本文件
    Then 响应状态码为 400
    And 响应应说明目标仓库不是测试代码仓