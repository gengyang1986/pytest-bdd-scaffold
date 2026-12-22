@api @security
Feature: 未认证访问受保护接口的校验

  Scenario: 未认证访问受保护接口返回未授权
    Given 准备一个未携带认证信息的接口客户端
    When 未认证访问受保护的项目列表接口
    Then 接口返回未授权状态码
