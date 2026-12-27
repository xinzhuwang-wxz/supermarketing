# 系统架构

一份活动简报可以服务多个账号。每个账号各自选用素材、修改文案、确认版本和记录发布结果。平台把这些关系保存在业务记录中，原会话结束后依然能回到对应作品。

```mermaid
flowchart TB
  UI[React 工作台] --> API[Web 服务与账号范围]
  Agent[受委托的 Agent] --> API
  Canvas[版本化工作流] --> API
  API --> Ops[经营 · 账号与目标]
  Ops --> Know[知识 · 素材和来源]
  Know --> Plan[决策 · 工作分配与计划]
  Plan --> Run[执行 · 制作与交付]
  Run --> Learn[改进 · 反馈与评估]
  Learn --> Ops
  Run --> Host[DSH 会话与工具]
  Run --> Channel[人工交付或已授权的渠道]
  Channel --> Learn
  API --> DB[(SQLite 与版本化文件)]
  Host --> Run
```

## 代码地图

| 边界 | 实现与数据所有者 |
| --- | --- |
| 装配 | [Web 模块注册](../apps/marketing/web/marketing_platform.py)将业务域绑定到服务。方法和路径冲突会在装配时拒绝。 |
| 工作台 | [页面声明](../apps/marketing/web/frontend/src/lib/pageNavigation.ts)与[页面加载](../apps/marketing/web/frontend/src/lib/navigationPlugins.ts)组织导航、查找、深链和按需挂载。 |
| 经营 | [经营账号](../apps/marketing/easel/operating_accounts.py)、[账号包](../apps/marketing/easel/account_packages.py)负责平台归属、授权代次及采用的规则版本。 |
| 知识 | [素材检索](../apps/marketing/easel/asset_retrieval.py)先限定可读范围，[节点上下文](../apps/marketing/easel/node_context.py)固定实际选择的输入与用途。 |
| 决策 | [工作分配](../apps/marketing/easel/work_allocation.py)处理时段、费用、频次与审核容量。[计划修订](../apps/marketing/easel/work_run_plan.py)判断哪些结果可复用。 |
| 执行 | [工作流服务](../apps/marketing/easel/skills_flow/service.py)、[稿件修订](../apps/marketing/easel/manuscript_edits.py)和[发布操作](../apps/marketing/easel/publish_operations.py)分别保存运行、人工修改和对外请求。 |
| 改进 | [作品观测](../apps/marketing/easel/feedback_observations.py)保存统计口径与修订。[试用](../apps/marketing/easel/improvement_trials.py)和[方法发布](../apps/marketing/easel/package_releases.py)决定后续采用哪个版本。 |
| 宿主 | [启动器](../apps/marketing/launch.py)连接 DSH 和应用。[营销插件](../apps/marketing/dsh/)对接工具、预算、媒体和时钟。宿主代码位于 `packages/`、`apps/cli/`、`apps/web/`、`native/system/` 和 `vendor/`。 |

## 跨模块约定

1. 账号编号决定业务归属。改名不转移授权。换绑之后核对当前主体和代次，再执行新动作。
2. 提交前保留输入版本与请求编号。相同请求遇到断线先查回原结果。用相同编号发送不同内容应被拒绝。
3. 手改和 Agent 修改并发时，保留基线和差异。改变标题、正文、媒体或目标后重新审核实际交付版本。
4. 调度投递、运行完成、稿件入库、平台受理、发表、通知与费用分别记录。单项失败时先查看原记录，再处理受影响的步骤。
5. 观测绑定作品、来源、指标、区间和分母。修订保留原始依据。演练与正式结果分开，阅读人数和阅读次数分开。
6. 手工批准、升级规则、修改权限是不同决定。自动试用受版本、范围和预算限制，重要变更由人决定。回退影响之后的运行。

## 跟踪一条请求

按[离线案例](../examples/README.md)先查看同一个选题下两个账号的稿件编号，再查看交付清单中的账号、版本和文件摘要。排查线上差异时从任务总览进入原稿和操作回执，核对版本和账号，再看工作流的实际输入、输出与费用。需要跨进程恢复时参考[运行指南](operations.md)。
