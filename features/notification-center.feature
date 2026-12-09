# language: zh-CN
# 契约来源（源仓 backend_web）：
#   src/main/java/com/lambdatest/app/controller/NotificationController.java
#   src/main/java/com/lambdatest/app/service/NotificationService.java
#   proto/notification.proto、proto/auth.proto
#   GET  /api/notifications/list?unreadOnly=&page=&pageSize=
#        -> 200 {total, unreadCount, notifications[{id,type,title,content,relatedType,relatedId,isRead,createdAt}]}
#        total 是「当前页条数」，unreadCount 是该用户的全量未读；列表按 createdAt 倒序，skip/take 实现分页
#   GET  /api/notifications/unread-count -> 200 {count}
#   POST /api/notifications/mark-read     {"notificationId": n} -> 200 {"message":"Marked as read"}
#   POST /api/notifications/mark-all-read                     -> 200 {"message":"All marked as read"}
#   POST /api/notifications/delete 只有 protobuf 形态：
#        DeleteNotificationRequest{int64 notification_id = 1} -> MessageResponse{message="Deleted"}
#   以上接口未登录统一 401（AuthHelper.requireCurrentUserId）
#
# 数据隔离：每个场景现注册一个随机账号（该账号通知从 0 开始），
# 通知不直接插库，而是走真实业务链路产生：新建需求 -> 状态流转到 developing / testing，
# RequirementService 会给对应责任人创建 TASK 通知（NotificationService.createNotification）。
@api
@notification
功能: 通知中心

  场景: 查看通知列表与未读数量
    假设 我登录了一个全新的通知测试账号
    并且 该账号有 2 条未读通知
    当 我查看通知列表第一页
    那么 通知列表接口应返回成功
    并且 通知列表应包含 2 条通知
    并且 列表返回的未读数量应为 2
    并且 未读数量接口应返回 2
    并且 通知列表应按创建时间倒序排列
    并且 每条通知都应包含必要字段

  场景: 只查看未读通知
    假设 我登录了一个全新的通知测试账号
    并且 该账号有 2 条通知且其中 1 条已被标记为已读
    当 我以只看未读的方式查看通知列表
    那么 通知列表接口应返回成功
    并且 返回的通知应全部为未读
    并且 通知列表应包含 1 条通知
    并且 已被标记的通知不应出现在未读列表中
    并且 未读数量接口应返回 1

  场景: 将单条或全部通知标记为已读
    假设 我登录了一个全新的通知测试账号
    并且 该账号有 2 条未读通知
    当 我把其中 1 条通知标记为已读
    那么 标记已读接口应返回成功
    并且 未读数量接口应返回 1
    并且 被我标记的通知在列表中应为已读
    当 我把全部通知标记为已读
    那么 全部已读接口应返回成功
    并且 未读数量接口应返回 0
    并且 我仍能看到 2 条通知且全部为已读

  场景: 删除通知
    假设 我登录了一个全新的通知测试账号
    并且 该账号有 2 条未读通知
    当 我删除其中 1 条通知
    那么 删除接口应返回成功
    并且 通知列表中不应再包含被删除的通知
    并且 未读数量接口应返回 1