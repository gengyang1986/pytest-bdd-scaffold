# 契约来源（源仓 backend_web @ main）：
#   src/main/java/com/lambdatest/app/controller/AiChatController.java
#     GET  /api/ai/chat/models   → 已全局启用的供应商 + 模型（含 allowCodeRead，不含任何凭据）
#     POST /api/ai/chat/stream   → SSE：meta → delta* → (tool|notice|reasoning|review_link)* → done / error
#     GET  /api/ai/chat/skills   → {skills, loaded}（斜杠命令 /skills 的数据来源）
#     GET  /api/ai/chat/history  → {messages:[{id,role,content,createdAt,...}]}（旧 → 新）
#   src/main/java/com/lambdatest/app/controller/ChatThreadsController.java
#     GET  /api/chat/threads     → 统一会话列表（AI + 人类），项含 id/kind/name/preview/avatar/lastActivityAt
#     POST /api/chat/sessions    → userIds 1 个 = 私聊（幂等），多个 = 群聊；201 + {id,kind,name}
#   src/main/java/com/lambdatest/app/controller/AgentSessionController.java
#     GET  /api/agent/sessions   → AI 会话（type: user / project / group）
#   src/main/java/com/lambdatest/app/controller/TestProjectController.java
#     GET  /api/test-projects/mine、GET /api/test-projects/{id}/members → 选取项目成员发起单聊/群聊
#   proto/chat.proto：ChatHistoryRequest{1:conversation_id,2:before_id,3:limit}、
#     ChatHistoryResponse{1:repeated ChatMessage{1:id,2:conversation_id,3:sender_id,4:content,5:created_at}}
#   前端交互：webapp/src/components/ai/AiChatDrawer.vue（斜杠命令 /models、/skills）、webapp/src/services/aiApi.js
# 工具活动：AI 只应调用只读工具（AgentTools 的查询类工具），分析源仓用 list_repos/get_repo_tree/read_repo_file/search_repo_code 等。

Feature: AI 助手与 Copilot 对话能力

  作为平台使用者
  我希望在 AI 助手面板里提问、用斜杠命令切换模型或加载技能、查看统一会话列表与历史消息，并能与项目成员私聊或建群
  以便借助模型与源仓代码分析，高效完成评审、设计与测试相关工作

  Scenario: 在 AI 助手面板提问并由助手调用只读工具分析源仓
    Given 我已登录测试平台
    When 我在 AI 助手面板提问请助手分析当前项目的源仓代码
    Then 事件流的第一帧应是 meta 帧并给出供应商与模型信息
    And 回复过程中 AI 调用的工具都应属于只读工具白名单
    And 事件流应以 done 或 error 帧结束
    And 助手回复应写入 AI 历史记录

  Scenario: 通过斜杠命令触发 AI 对话动作
    Given 我已登录测试平台
    When 我在 AI 助手输入框输入斜杠命令 "/models"
    Then 助手面板应展示已启用供应商的模型列表
    When 我在 AI 助手输入框输入斜杠命令 "/skills"
    Then 助手面板应展示技能目录与当前会话已加载的技能
    And 斜杠命令不应在 AI 历史中产生新的对话消息

  Scenario: 查看 AI 会话列表与历史消息
    Given 我已登录测试平台
    When 我打开 AI 助手面板查看统一会话列表
    Then 会话列表应包含 AI 会话与人类会话的分类与预览
    And AI 助手的历史消息应包含角色与内容，并按时间从旧到新排列

  Scenario: 与项目成员发起单聊或创建群聊并查看聊天记录
    Given 我已登录测试平台且所属项目还有其他成员
    When 我与该项目的一位成员发起单聊
    Then 会话列表中应出现该私聊会话
    When 我选择项目中的多名成员创建群聊
    Then 会话列表中应出现该群聊会话且名称与创建时一致
    And 我应能查看该会话的聊天记录