# language: zh-CN
# 契约来源（源仓 backend_web）：
#   proto/auth.proto、src/main/java/com/lambdatest/app/controller/AuthController.java
#   POST /api/auth/register  Content-Type/Accept: application/x-protobuf
#        成功 201 + MessageResponse{message="注册成功"}
#        （注：当前环境实际返回 200 + 同样成功文案，成功码待与后端确认；
#          前置步骤已放宽为 200/201，成功码契约由「新账号注册成功」场景单独校验）
#        用户名重复 400 + MessageResponse{message="用户名已存在"}；邮箱重复 400 + MessageResponse{message="邮箱已被注册"}
#   POST /api/auth/login     Content-Type/Accept: application/x-protobuf
#        成功 200 + AuthResponse{tokens,user}；账号不存在/密码错误 401 且响应体为空
#   GET  /api/auth/current   需请求头 satoken；无令牌 401
# 用例不依赖既有账号：每个场景用随机用户名/邮箱自注册，可重复执行。
@api
@auth
功能: 认证接口注册与登录

  场景: 新账号注册成功
    当 我用随机账号通过接口注册
    那么 接口响应状态码为 201
    并且 响应提示为 "注册成功"

  场景: 重复用户名注册被拒绝
    假设 我已通过接口注册了一个随机账号
    当 我用同一用户名再次注册
    那么 接口响应状态码为 400
    并且 响应提示为 "用户名已存在"

  场景: 重复邮箱注册被拒绝
    假设 我已通过接口注册了一个随机账号
    当 我用同一邮箱但不同用户名注册
    那么 接口响应状态码为 400
    并且 响应提示为 "邮箱已被注册"

  场景: 新账号登录成功并返回有效令牌
    假设 我已通过接口注册了一个随机账号
    当 我用该账号和正确密码登录
    那么 接口响应状态码为 200
    并且 登录响应应包含有效的访问令牌与刷新令牌
    并且 登录响应中的用户名与邮箱应与注册信息一致
    并且 使用返回的访问令牌可以获取当前用户信息

  场景: 密码错误登录失败
    假设 我已通过接口注册了一个随机账号
    当 我用该账号和错误密码登录
    那么 接口响应状态码为 401
    并且 登录响应体为空

  场景: 不存在的账号登录失败
    当 我用不存在的账号和某个密码登录
    那么 接口响应状态码为 401

  场景: 未携带令牌访问当前用户信息被拒绝
    当 我不带令牌请求当前用户信息
    那么 接口响应状态码为 401