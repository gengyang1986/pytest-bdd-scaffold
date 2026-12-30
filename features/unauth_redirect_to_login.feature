@ui
@web
Feature: 未登录访问首页跳转

  Scenario: 未登录访问首页跳转到登录页
    Given 未登录状态打开首页
    Then 页面应跳转到登录页
