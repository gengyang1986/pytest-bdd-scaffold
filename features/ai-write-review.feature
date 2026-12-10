# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/AiWriteReviewController.java
#     GET    /api/ai-review?kind=&status=         可见项目下的 AI 产出（status 默认 pending；rejected / failed / all 可查）
#     GET    /api/ai-review/count                 「待我处理」数量（pending_review 且我有权审核）
#     POST   /api/ai-review/{kind}/{id}/approve   通过（requirement / issue / testcase / testdesign / feature / change）
#     POST   /api/ai-review/{kind}/{id}/reject    驳回 + 意见
#     PUT    /api/ai-review/{kind}/{id}           编辑待审核内容（保存后仍保持待审核，不转正）
#     POST   /api/ai-review/{kind}/{id}/owner     改责任人（新责任人须为同项目成员）
#     POST   /api/ai-review/feature/{id}/version  改版本（不改审核状态、不触发推送）
#     POST   /api/ai-review/feature/{id}/title    重命名（不改审核状态、不触发推送）
#     POST   /api/ai-review/feature/{id}/retry    推送失败后重试（可先改仓库认证方式）
#     DELETE /api/ai-review/{kind}/{id}           软删除，删除后从「待我审核」消失
#   src/main/java/com/lambdatest/app/aireview/AiWriteReviewService.java
#     状态：requirement/issue = pending_review，testcase/testdesign = review_status=pending_review，
#           feature 产物 = pending；通过 → 转正 / pushed / failed，驳回 → rejected（仍不进正式列表）
#     权限：可见 = 项目成员（非成员 404）；审核动作 = 责任人 或 项目管理员/sysadmin（否则 403）
#   src/main/java/com/lambdatest/app/aireview/AiTestArtifactService.java（feature 产物状态机与推送失败可重试）
# 执行约定：审核类动作会真实处理环境中的待审核数据，请在测试环境执行；
#   环境里没有对应待审核数据时相关场景按 skip 处理（不伪造数据）。
@api
@ai-review
功能: AI 写入产出的待审核与推送

  场景: 查看待我审核的 AI 产出并按类型过滤与统计数量
    当 我查询默认的待我审核 AI 产出列表
    那么 接口应返回状态码 200
    并且 列表中每条产出的状态都应为待审核
    并且 按每种类型分别过滤时应只返回该类型，且各类型条数之和等于总数
    并且 「待我处理」数量应等于列表中我可审核的待审核产出条数

  场景: 通过审核后产出落库并推送到测试仓
    假设 环境中存在一条我有权限审核的待审核 AI 产出
    当 我通过审核这条待审核产出
    那么 审核接口应返回状态码 200
    并且 审核结果状态不应再是待审核
    并且 该产出应从待我审核列表中消失
    并且 「待我处理」数量应比审核前少一条
    并且 若该产出是 BDD feature，则推送结果应为 "pushed" 或 "failed"，且失败时带可读原因
    并且 若该 BDD feature 推送成功，则应在「AI 测试代码」列表中状态为 "pushed" 并记录推送分支

  场景: 填写原因驳回 AI 产出
    假设 环境中存在一条我有权限审核的待审核 AI 产出
    当 我填写驳回原因 "AI 生成的标题与需求描述不一致" 并驳回该产出
    那么 驳回接口应返回状态码 200
    并且 审核结果中的状态应为 "rejected"
    并且 该产出应从待我审核列表中消失
    并且 以 "rejected" 状态查询时应能看到该产出，并带有刚才填写的驳回意见

  场景: 编辑待审核内容或改派责任人后仍保持待审核
    假设 环境中存在一条我有权限审核的可编辑待审核内容
    当 我把它的标题改为带随机后缀的新标题
    并且 我把它的责任人改派给同项目的另一名成员
    那么 编辑与改派接口都应返回状态码 200
    并且 该产出仍应出现在待我审核列表中且状态仍为待审核
    并且 列表中的标题应为修改后的标题，责任人也应为新改派的成员

  场景: BDD feature 产物改版本或重命名不影响审核状态与推送
    假设 环境中存在一条我有权限管理的待审核 BDD feature 产物
    当 我把该 feature 产物的版本改为其项目内已有的一个版本
    并且 我把该 feature 产物重命名为带随机后缀的标题
    那么 改版本与重命名接口都应返回状态码 200
    并且 该 feature 产物的状态仍应为 "pending"
    并且 待我审核列表中该产物的标题与版本应已更新
    并且 该产物不应出现在推送失败列表中

  场景: 推送失败的 feature 在修正认证后重试推送
    假设 环境中存在一条我有权限处理且推送失败的 BDD feature 产物
    当 我确认该 feature 产物所属测试仓的认证配置
    并且 我重试推送该 feature 产物
    那么 重试接口应返回状态码 200
    并且 重试结果状态应为 "pushed" 或 "failed"
    并且 若重试仍失败则应保留可读的失败原因
    并且 若重试成功则该产物不应再出现在推送失败列表中

  场景: 删除 AI 产出后从待审核列表消失
    假设 环境中存在一条我有权限审核的待审核 AI 产出
    当 我删除这条待审核 AI 产出
    那么 删除接口应返回状态码 200，且结果为 "deleted"
    并且 该产出应从待我审核列表中消失
    并且 「待我处理」数量应比删除前少一条
    并且 再次删除该产出应返回 404