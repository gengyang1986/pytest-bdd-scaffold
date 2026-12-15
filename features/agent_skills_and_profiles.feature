# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/AgentSkillController.java    -> /api/agent-skills
#   src/main/java/com/lambdatest/app/controller/AgentProfileController.java  -> /api/agent-profiles
#   src/main/java/com/lambdatest/app/agent/AgentSkillService.java（校验、归属权限、视图字段）
#   src/main/java/com/lambdatest/app/agent/AgentProfileService.java（配置档案 + skillIds 挂载）
#   src/main/java/com/lambdatest/app/config/ApiLoginFilter.java（/api/** 需 satoken，auth 公开路径除外）
# 说明：用户级（scope=user）资源只依赖本人身份即可维护，因此用例自注册随机账号后登录，
#       baseUrl / 账号 / token 全部来自环境配置，不硬编码、可重复执行。
@api
@agent
功能: 智能体技能与 Agent 配置档案

  背景:
    假设 我以已登录的测试账号身份调用技能与配置档案接口

  场景: 查看技能列表及其指令长度预算
    当我按级别 "system" 查询技能列表
    那么 响应状态码为 200
    并且 技能列表中的每项都包含名称、级别与指令字段
    当我查询技能指令长度预算
    那么 响应状态码为 200
    并且 预算中的正文预算等于总预算减去目录预算

  场景: 新建、编辑与删除技能
    当我创建一个用户级技能
    那么 响应状态码为 201
    并且 返回的技能包含创建时提交的名称、级别与指令
    当我用相同名称在同一归属下再次创建技能
    那么 响应状态码为 422
    并且 错误提示包含 "同一归属下已存在同名技能"
    当我更新该技能的描述与指令正文
    那么 响应状态码为 200
    并且 返回的技能描述与指令正文已更新
    当我删除该技能
    那么 响应状态码为 204
    并且 该技能不再出现在我的用户级技能列表中
    当我再次更新该技能
    那么 响应状态码为 404

  场景: 导入 zip 技能包并查看包内文件与内容
    当我导入一个包含 SKILL.md 与 references 的技能包
    那么 响应状态码为 201
    并且 导入的技能名称与描述来自 SKILL.md 的 frontmatter
    当我查看该技能的文件列表
    那么 响应状态码为 200
    并且 文件列表包含 references 下的两个文件
    当我读取该技能的文件内容 "references/guide.md"
    那么 响应状态码为 200
    并且 返回的文件内容与包内文本一致
    并且 返回的文件内容类型为 "text/markdown"

  场景: 下载技能文件
    假设 我导入了一个带 references 的技能包
    当我下载该技能的文件 "references/guide.md"
    那么 响应状态码为 200
    并且 响应头以附件形式声明文件名为 "guide.md"
    并且 下载到的字节与包内文本一致
    当我下载该技能中不存在的文件 "references/missing.md"
    那么 响应状态码为 404

  场景: 维护 Agent 配置档案
    假设 我已创建了一个用户级技能
    当我创建一个挂载该技能的 Agent 配置档案
    那么 响应状态码为 201
    并且 返回的配置档案挂载了该技能
    当我更新该配置档案的描述与系统提示词并清空技能挂载
    那么 响应状态码为 200
    并且 返回的配置档案技能挂载为空
    当我删除该配置档案
    那么 响应状态码为 204
    并且 该配置档案不再出现在我的用户级配置列表