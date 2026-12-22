@api @auth
Feature: 经理角色认证接口自动化测试

  Scenario: 经理账号登录获取认证信息
    Given 使用 manager 角色的登录凭据
    When 使用该凭据获取 manager 角色的认证请求头
    Then manager 认证请求头中包含授权相关字段
