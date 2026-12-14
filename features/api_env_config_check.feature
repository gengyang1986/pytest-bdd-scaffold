Feature: 接口环境配置检查
  作为自动化测试套件
  我需要确认必要的环境变量已经正确配置
  以便接口测试能够稳定执行

  @smoke @api
  Scenario: API_BASE_URL_env_configured
    Given 测试环境变量已加载
    When 读取接口基础地址配置
    Then 应能获取到非空的 API_BASE_URL
