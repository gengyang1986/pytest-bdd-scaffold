@api @auth @smoke
Feature: 认证接口自动化测试

  Scenario: 管理员账号登录获取认证信息
    Given 使用 admin 角色的登录凭据
    When 使用该凭据获取 admin 角色的认证请求头
    Then admin 认证请求头中包含授权相关字段
