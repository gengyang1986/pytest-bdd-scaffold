# language: zh-CN
# 被测对象：DeepSeek 官网公开页面（版本发布信息）。外部公开站点，非本项目代码。
# 站点地址只从环境变量读取：
#   DEEPSEEK_SITE_URL      官网根地址（本 feature 访问 /en/ 与 /en/news/）
#   DEEPSEEK_API_DOCS_URL  API 文档根地址（发布说明页场景需要；首页公告横幅自带绝对链接）
# 场景标题命名约定：只使用中英文、数字与下划线，不要出现「.」「-」和空格。
#   执行器会用场景标题拼 pytest -k "场景A or 场景B ..."，含点号/连字符会让 -k 表达式解析失败
#   （ERROR: Wrong expression passed to '-k': ... expected end of input; got identifier）。
# 页面实地核对（2026-12-15）：
#   首页公告横幅   /en/ 顶部整行链接，target=_blank，点击后在新标签页打开更新日志
#   API 更新日志   /updates/ 首条为 "Date: 2026-12-14" + "DeepSeek-V4.1-Flash-1214 Update"
#   发布说明页     /news/news261214/，含并行工具调用、Computer Use 与 Hugging Face / ModelScope 权重链接
#   研究与动态     /en/news/ 首条为 V4.1-Flash 发布新闻（September 10, 2026）
# 版本号、日期、性能指标与文案属快照数据：官方发新版后需同步更新本 feature，
# 用例失败即「官网发布内容已变更」的信号，属于预期结果。
@ui
@web
功能: DeepSeek 官网版本发布信息

  场景: 官网首页公告横幅指向最新版本更新日志
    假设 我打开 DeepSeek 官网首页
    那么 首页公告横幅应提示最新版本 "V4.1-Flash-1214"
    并且 首页公告横幅应链接到 API 文档更新日志
    当 我点击首页公告横幅
    那么 页面应进入 API 文档更新日志

  场景: API更新日志首条为最新版本并说明兼容性
    假设 我打开 DeepSeek 官网首页
    当 我点击首页公告横幅
    那么 更新日志首条日期应为 "2026-12-14"
    并且 更新日志首条标题应为 "DeepSeek-V4.1-Flash-1214 Update"
    并且 更新日志首条内容应包含 "The API calling method and pricing remain unchanged"
    并且 更新日志首条内容应包含 "deepseek-flash"

  场景: API更新日志首条列出最新版本的性能基线指标
    假设 我打开 DeepSeek 官网首页
    当 我点击首页公告横幅
    那么 更新日志首条内容应包含 "Terminal Bench 4.1: 61.1"
    并且 更新日志首条内容应包含 "Terminal Bench Science 0.1: 46.5"
    并且 更新日志首条内容应包含 "SWE-sweep: 13.1"
    并且 更新日志首条内容应包含 "OSWorld V2.1: 83.3"
    并且 更新日志首条内容应包含 "THU-ResearchMath: 65.7"

  场景: API更新日志首条列出并行工具调用与ComputerUse能力
    假设 我打开 DeepSeek 官网首页
    当 我点击首页公告横幅
    那么 更新日志首条内容应包含 "parallel tool calls"
    并且 更新日志首条内容应包含 "Computer Use"
    并且 更新日志首条内容应包含 "DSH CUA, Trycua, and Codex CUA"

  场景: V4_1_Flash_1214发布说明页给出能力要点与开源权重
    假设 我打开 API 文档的 V4.1-Flash-1214 发布说明页
    那么 发布说明页主标题应为 "DeepSeek-V4.1-Flash-1214: More Autonomy, Less Effort"
    并且 发布说明正文应包含 "parallel tool calls"
    并且 发布说明正文应包含 "Computer Use"
    并且 发布说明页应提供 Hugging Face 权重地址
    并且 发布说明页应提供 ModelScope 权重地址

  场景: 研究与动态列表首条为V4_1_Flash发布新闻
    假设 我打开 DeepSeek 官网「研究与动态」列表页
    那么 列表页主标题应为 "Research & News"
    并且 列表首条新闻应显示日期 "September 10, 2026"
    并且 列表首条新闻应显示标题 "Introducing DeepSeek-V4.1-Flash: smarter, faster, more efficient."
    当 我点击列表首条新闻
    那么 页面应进入该发布新闻详情页
    并且 详情页主标题应包含 "Introducing DeepSeek-V4.1-Flash"

  场景: V4_1_Flash发布新闻详情页给出技术报告与关键卖点
    假设 我打开 DeepSeek 官网「研究与动态」列表页并进入首条新闻
    那么 详情页应提供技术报告链接 "Read Paper"
    并且 详情页正文应包含 "552B-parameter MoE"
    并且 详情页正文应包含 "1/4 the HBM"
    并且 详情页正文应包含 "1/8 the SSD storage"
    并且 详情页正文应包含 "Set your model to deepseek-flash"

  场景: V4_1_Flash发布新闻详情页目录锚点可跳转
    假设 我打开 DeepSeek 官网「研究与动态」列表页并进入首条新闻
    当 我点击详情页目录锚点 "Smaller KV cache. Bigger savings."
    那么 页面应定位到该锚点