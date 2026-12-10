# language: zh-CN
# 契约来源（源仓 backend_web @ main）：
#   src/main/java/com/lambdatest/app/controller/BddTestController.java
#     POST /api/projects/{projectId}/bdd-tests/generate         body{sourceRepoId,sourceRef,version,providerId,modelId}
#          provider.allow_code_read!=true → 422 {error:"该供应商未开启「允许读取代码」，请在「模型设置」开启后再生成。"}
#          成功 → {items:[{id,title,framework,featurePath,stepsPath,status}],count} + 兼容回传首个 feature 字段
#     POST /api/projects/{projectId}/bdd-tests/{id}/update       基于最新代码重生成 → 新产物 + previousContent/newContent/changed，不覆盖原产物
#     GET  /api/projects/{projectId}/bdd-tests/test-code         摘要列表（pending/approved/pushed，不含 feature/steps 正文）
#     GET  /api/projects/{projectId}/bdd-tests/test-code/{id}     详情（featureContent/stepsContent）
#     GET  /api/projects/{projectId}/bdd-tests/test-code/{id}/evidence  测试依据（repo_file/requirement/issue）
#     GET  /api/projects/{projectId}/bdd-tests/artifacts          陈旧与影响面（stale/diffAvailable/affected/matchedFiles/sourceFiles）
#     GET  /api/projects/{projectId}/bdd-tests/artifacts/{id}/impact
#     POST /api/projects/{projectId}/bdd-tests/scaffold           按框架幂等补全脚手架（ok/noChange/branch/added/skipped/error）
#     POST /api/projects/{projectId}/bdd-tests/run                手动运行（默认关，app.bdd.runner.enabled=false → 422 提示未启用）
#     GET  /api/projects/{projectId}/bdd-tests/runs               运行记录列表（不含日志）
#     GET  /api/projects/{projectId}/bdd-tests/features?ref=      浏览测试仓已提交 feature（path/name/content）
#     POST /api/projects/{projectId}/bdd-tests/sync-cases         测试仓 feature/scenario → 测试用例（insert-only）
#   src/main/java/com/lambdatest/app/bdd/BddTestGenerationService.java（落库为 pending 待审核；无测试仓/框架非法不落库）
#   src/main/java/com/lambdatest/app/bdd/BddFrameworkProfile.java（pytest-bdd：features/&lt;slug&gt;.feature + tests/test_&lt;slug&gt;.py）
#   src/main/java/com/lambdatest/app/bdd/BddStalenessService.java（source_sha 变化 → stale；diff 不可得 → diffAvailable=false 退化）
# 执行环境变量（不写默认值）：API_BASE_URL / API_TOKEN / BDD_PROJECT_ID / BDD_MODEL_ID /
#   BDD_PROVIDER_ID（已开启「允许读取代码」）/ BDD_NO_CODE_READ_PROVIDER_ID / BDD_SOURCE_REPO_ID /
#   BDD_SOURCE_REF / BDD_VERSION / BDD_ARTIFACT_ID
@api
@bdd
功能: AI 生成 BDD 测试

  场景: 基于源仓代码生成 BDD feature 与配套 step 待审核产物
    假设 项目已配置源仓与 pytest-bdd 测试仓并启用了允许读取代码的供应商
    当 我在项目页以该供应商的模型发起生成 BDD 测试
    那么 接口返回 200 且至少落成一条待审核产物
    并且 每条产物的 feature 与 step 路径符合 pytest-bdd 布局
    并且 产物记录源仓来源信息与读取过的源文件清单
    并且 该产物出现在 AI 测试代码只读列表的摘要里

  场景: 一次分析生成多个业务 feature 并分别落成待审核产物
    假设 项目已配置源仓与 pytest-bdd 测试仓并启用了允许读取代码的供应商
    当 我在项目页以该供应商的模型发起生成 BDD 测试
    那么 返回的 items 数量不少于 2 且与 count 一致
    并且 每条产物都是待审核状态且 feature 路径互不重复
    并且 每条产物都能在 AI 测试代码列表里按 id 找到

  场景: 供应商未开启允许读取代码时拒绝生成
    假设 项目已配置测试仓并存在一个未开启允许读取代码的供应商
    当 我用该供应商的模型发起生成 BDD 测试
    那么 接口返回 422 且错误信息提示开启允许读取代码
    并且 待审核产物数量没有增加

  场景: 在 AI 测试代码视图中查看 feature 内容与测试依据
    假设 本项目已存在一条 AI 生成的 BDD feature 产物
    当 我读取 AI 测试代码只读列表
    那么 列表项包含标题、状态、框架与文件路径但不含 feature 正文
    当 我读取该产物的详情与测试依据
    那么 详情返回 feature 与 step 正文
    并且 测试依据列表每一条都带有来源类型与仓库路径

  场景: 基于最新代码重新生成并与测试仓现有内容对比差异
    假设 本项目已存在一条 AI 生成的 BDD feature 产物
    当 我基于最新代码对该产物发起重新生成
    那么 返回的新产物是待审核状态且 id 与原产物不同
    并且 响应同时给出测试仓现有内容与新内容及是否变化
    并且 原产物状态与正文未被覆盖

  场景: 标记陈旧产物并查看其影响面
    假设 本项目已存在一条带源仓来源信息的 BDD feature 产物
    当 我查询项目的产物陈旧与影响面列表
    那么 每条记录都给出是否陈旧、diff 是否可得与受影响文件
    并且 陈旧记录给出生成时与当前源仓 sha 的差异
    当 我查询该产物的影响面详情
    那么 该产物的受影响文件是它读取文件清单的子集

  场景: 补全测试仓脚手架、手动运行 BDD 并浏览测试仓 feature
    假设 我是项目管理员且项目已配置 pytest-bdd 测试仓
    当 我对项目触发补全测试仓脚手架
    那么 补全结果给出分支、已新增与已跳过的文件清单
    并且 再次补全不会新增文件（已存在的文件不被覆盖）
    当 我在 BDD 查看器触发手动运行
    那么 运行要么返回运行记录要么提示旧版运行未启用
    并且 运行记录列表对本项目成员可读
    并且 浏览测试仓 feature 返回带路径与内容的 feature 列表

  场景: 把测试仓新增的 feature 与场景同步为测试用例
    假设 我是项目管理员且测试仓的推送分支已有 feature 文件
    当 我对项目触发把测试仓 feature 与场景同步为测试用例
    那么 同步结果给出 feature、模块与新建用例数量且没有错误
    并且 再次同步不会重复创建用例