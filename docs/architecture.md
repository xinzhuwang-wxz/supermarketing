# 系统架构

图书馆为「声音地图工作坊」准备三份作品。馆讯写报名长文，亲子共读做分步图卡，影像社团剪一段保留现场声的演示短片。三份作品共用活动时间和地点，各有账号、素材范围和交付版本。落笔画点的手部近景还没拍到，只有依赖它的图卡教程要等。若活动临时改期，编辑则要找出所有引用旧日期的版本。

活动简报记录共同事实，逐号工作记录各自的目标，节点记录实际输入，交付记录指向具体版本。接手时先找到这些对象，再决定要重做哪一步。

## 从入口到持久记录

```mermaid
flowchart TB
    UI[工作台] --> API[业务服务]
    Agent[受委托的 Agent] --> API
    Canvas[工作流画布] --> API
    API --> Scope[账号与授权检查]
    Scope --> Goals[经营]
    Scope --> Knowledge[知识]
    Scope --> Plan[决策]
    Scope --> Delivery[执行]
    Scope --> Learn[改进]
    Goals --> Records[(业务记录与文件)]
    Knowledge --> Records
    Plan --> Records
    Delivery --> Records
    Learn --> Records
    Delivery --> Host[DSH 会话与工具]
    Delivery --> Out[人工交付或授权渠道]
```

图中五项职责按维护的业务事实划分，可以在同一个应用内协作。[启动器](../apps/marketing/launch.py)连接营销 Web 应用与 DeepSeek Harness（DSH）。[Web 入口](../apps/marketing/web/app.py)创建服务实例，[业务模块注册表](../apps/marketing/web/marketing_platform.py)将路由绑定到这些服务，并在加载一组模块前检查模块名与 HTTP 方法、路径是否冲突。

**工作台**从[任务总览](../apps/marketing/web/frontend/src/components/OperationsInbox.tsx)定位待处理对象。[收件箱查询](../apps/marketing/easel/operations_inbox.py)汇集稿件、发布和媒体任务等信息。打开列表只读取记录，实际修改交给相应业务接口。[页面声明](../apps/marketing/web/frontend/src/lib/pageNavigation.ts)区分跟随当前工作区账号的视图和自行选择账号的视图。

**Agent**可以接手有限的工作。例如，编辑把馆讯的一个平台版本委托给 Agent 补上报名来源。[稿件工具桥](../apps/marketing/easel/manuscript_mcp.py)把调用交给[协作服务](../apps/marketing/web/editorial_desk.py)。提交时服务在稿件锁内再次检查授权和归属。单稿委托不含裁决冲突、转授权、排期或发布权限。

**工作流画布**允许自由摆放卡片、连线和设置分支。布局决定阅读方式，端口、连线、条件和输入映射决定运行方式。[画布](../apps/marketing/web/frontend/src/components/SkillsFlowCanvas.tsx)也提供另一条人工路径。在[「接手已有稿件」](../apps/marketing/web/frontend/src/components/SkillsFlowHandoff.tsx)中选中已授权版本，预览再应用修改。[接手接口](../apps/marketing/web/skills_flow_handoff.py)复核浏览器会话、账号代次与当前选择，并拒绝拿 Agent 委托代替人工操作。这次修改不会变成以后每轮重复执行的节点。

### DSH 和营销应用分别负责什么

[DSH 适配器](../apps/marketing/easel/harnesses/dsh.py)接入原生会话、模型回合和工具事件。连接中断后，适配器按原回合查结果，避免重复递交提示。[营销插件](../apps/marketing/dsh/)为宿主接入工具预算、媒体标识和定时投递。营销应用持有经营账号、稿件修订、业务运行、审批及渠道回执。查工具发生过什么用会话记录，查哪个版本已经交付用业务记录。

## 经营 · 给三份工作确定归属

[经营账号](../apps/marketing/easel/operating_accounts.py)提供稳定的账号编号。显示名可以变化，平台绑定则有独立的代次。换绑后，新动作要按当前平台主体、代次和动作权限判断。原操作仍按原身份查回。[账号包](../apps/marketing/easel/account_packages.py)保存这个账号面向谁、采用哪些样例、交付有什么要求。修改写作规则和改变平台授权是两个独立操作。

[活动简报与信号](../apps/marketing/easel/marketing_signals.py)保存活动目标、事实和来稿修订。工作坊的通知可以成为三份工作的共同依据。追踪其中一份时，按问题选择标识。

| 要查的问题 | 应保留的标识 | 记录所在处 |
| --- | --- | --- |
| 工作归谁，执行时用了哪次绑定 | `accountId`、`bindingGeneration` | 经营账号与当次操作 |
| 选中的原稿和平台改稿是哪份 | `manuscriptId`、`variantId`、`revision` | [稿库](../apps/marketing/easel/manuscripts.py)与[编辑历史](../apps/marketing/easel/manuscript_edits.py) |
| 哪套方法执行了哪一轮 | `flowId`、流程版本、`runId` | [工作流服务](../apps/marketing/easel/skills_flow/service.py) |
| 一次点击是否已经生效 | `requestId` 与原参数 | 对应业务命令的处理记录 |
| 实际向平台提交过什么 | `operation_id`、原载荷摘要、渠道回执 | [发布操作](../apps/marketing/easel/publish_operations.py) |

这些编号分别属于不同业务对象。例如，同一稿件可以经过多次编辑，一次流程也可能没有生成任何稿件。只有在步骤产出中取得稿件编号，才能沿这次运行跳转到相应版本。

## 知识 · 找到可以用在这一步的材料

[素材知识](../apps/marketing/easel/asset_knowledge.py)将原件版本上的标注与账号对用途的判断分开。现场录音里有翻书声，是素材信息。影像社团是否可以把这一段声音放进短片，还取决于授权范围和使用目的。

[素材检索](../apps/marketing/easel/asset_retrieval.py)在可见范围中找候选。[节点上下文](../apps/marketing/easel/node_context.py)按用途选择账号包字段、素材和片段，保存实际取用的内容。选题环节关注读者和账号定位，制作环节需要语气、画面及交付要求，对外使用还要复核限制。排查一次选材时，应查这一步的输入记录，今天的检索结果可能已经变了。

亲子共读的图卡如果只有成品图，编辑可以在简报中注明要补拍落笔的手部近景。已在目录中登记对应套件和变体时，还可把近景列入[拍摄计划](../apps/marketing/easel/capture_planning.py)，再从[回传入口](../apps/marketing/easel/capture_returns.py)核对补拍文件。[作品谱系](../apps/marketing/easel/creative_lineage.py)则支持反查实际采用的素材、交付文件和反馈依据。

## 决策 · 分配工作，再修订计划

[账号匹配](../apps/marketing/easel/candidate_routing.py)根据候选工作与可用材料形成逐号选择。[工作分配](../apps/marketing/easel/work_allocation.py)在同一事务中处理预算、频次、截止时间和共享审核容量。三个账号即使都能做，也要考虑编辑当天能审完多少份。

[逐号工作运行](../apps/marketing/easel/work_runs.py)保留原工作、资源预留和制作尝试。[计划修订](../apps/marketing/easel/work_run_plan.py)按字段记录简报基线，用依赖关系计算变更影响，并检查可复用的成果。补齐近景时，沿图卡节点检查依赖它的排版和审核。改期时，沿共同事实核查三份作品，已对外交付的版本还要单独处理。改写计划不会撤回外部结果。

这里要区分两种运行。逐号工作运行围绕某项业务目标调整执行计划。Skills Flow 围绕可重复的方法保存图、启用版本并创建运行。排查前者先找原工作和计划，排查后者先找流程版本和本轮输入。

## 执行 · 从节点到作品

[图校验](../apps/marketing/easel/skills_flow/graph.py)处理依赖、分支和有界循环。[FlowService](../apps/marketing/easel/skills_flow/service.py)在启用时固定节点声明、配置、数据集和子流程等依赖。[执行器](../apps/marketing/easel/skills_flow/runner.py)按图推进并保存步骤进度。[流程委托](../apps/marketing/easel/skills_flow/grants.py)绑定账号、代次、会话与启用版摘要，受委托的 Agent 可发起相应运行。调整节点位置只修改草稿。试运行取当前草稿，正式运行取启用版。启用或回退会清除原委托，需要重新授权。用[原样本再试](../apps/marketing/easel/skills_flow/rehearsal.py)可以比较两版流程，人工决定仍需重新作出。

以馆讯为例，[通用采编流程](../apps/marketing/easel/editorial_flow.py)依次组织来源、选题、写稿、独审与返修，再把合格稿送到待审区。[生成要求](../apps/marketing/easel/generation_contract.py)把账号要求、技能和任务输入固定到本次检查。缺少所需来源或图位时，可以查回缺件。即使本轮顺利结束，也可能没有合格稿件。栏目配置方法见[扩展指南](extensions.md)。

影像社团遇到视频生成中断时，先查[媒体任务](../apps/marketing/easel/media_tasks.py)的原任务编号、服务配置和输出位置。任务完成后，文件记录中包含大小、版本和摘要。如果剪辑人员后来替换了成片，恢复时要核对目标文件，避免用生成结果覆盖手改。

### 编辑和 Agent 同时修改馆讯

假定两人都从修订 3 开始。编辑在[图文编辑器](../apps/marketing/web/frontend/src/components/ArticleCanvas.tsx)移动段落和图片，Agent 同时提交标题修改。[编辑服务](../apps/marketing/easel/manuscript_edits.py)比较基线、当前内容和新提交，合并能够独立处理的差异。若双方改写了同一处报名时间，或出现来源争议、图位冲突，服务保留冲突供人判断。重新打开原稿可按请求编号查回修改结果。

改稿会影响原有审核结论。定稿前核对最新内容、素材和目标账号。对逐号作品，[交付审批](../apps/marketing/easel/creative_approval.py)把内容、文件和检查证据的摘要固定在具体版本上。审批记录说明当时确认了什么，渠道结果还要另查。

### 何时查回、重试或确认

| 看到的状态 | 下一步 |
| --- | --- |
| 提交后页面断线 | 先按原请求查回。工作流在账号范围内保存请求编号与参数指纹，重复请求可取回原结果或对应运行。换参数复用原编号会遇到冲突。 |
| 运行仍为 `running`，执行曾中断 | 核对原运行和当前执行者，按 `resume` 续接。已失败的 `failed` 运行才使用 `retry`。两者都会重新核对授权和固定版本。 |
| 运行停在 `waiting` | 从原运行打开具体步骤，人工确认带上本次 `waitId`。旧页面上的确认无法批准新的等待点。 |
| 已经取消 | 取消终止后续推进，保留已完成的本地操作。对外请求仍按原操作核实。 |

### 调度、稿库和渠道各有回执

```mermaid
flowchart LR
    Tick[时钟投递] --> Round[调度轮次]
    Round --> Run[业务运行]
    Run --> Empty[无合格稿或待返修]
    Run --> Draft[稿库待审版本]
    Draft --> Review[确认版本和目标]
    Review --> Manual[人工交接]
    Review --> Send[获授权的渠道操作]
    Send --> Saved[平台草稿]
    Send --> Live[发表结果]
```

上图以采编工作流为例。交付方式由账号和渠道支持的动作决定。已审作品的[定时交付](../apps/marketing/easel/scheduled_effects.py)有单独的操作记录。

1. [DSH 定时入口](../apps/marketing/easel/flow_schedule_dsh.py)报告投递，[调度服务](../apps/marketing/easel/flow_schedule.py)按流程和绑定记录轮次。检查业务完成情况要进入关联运行。
2. [采编交稿](../apps/marketing/easel/editorial_flow_delivery.py)返回新建或复用结果。核对稿件和平台版本编号，区分本地待审稿与平台草稿。
3. 人工交付保留[交接记录](../apps/marketing/easel/manual_deliveries.py)。使用渠道时，按[动作能力](channels.md)检查受理结果、[草稿回读](../apps/marketing/easel/live_draft_receipt.py)或[发表证据](../apps/marketing/easel/publication_evidence.py)。导出文件、平台保存草稿和作品对外可见是三种事实。
4. [发布操作](../apps/marketing/easel/publish_operations.py)先持久化远端回执，再写本地记录。远端已成功而本地日历写入失败时，按原操作补记本地结果。远端结果为 `unknown` 时先对账，避免再次发送。

## 改进 · 让下一次选择有依据

收到“到哪里领号”的读者问题后，先确认来源是哪一份作品。[反馈观测](../apps/marketing/easel/feedback_observations.py)按账号和实际作品保存指标、时间窗、单位及分母。对照时分别记录曝光、有效问题、成本等指标。缺失观测要保持未知。模型已响应、已取得[用量](../apps/marketing/easel/editorial_flow_usage.py)和已核实[费用](../apps/marketing/easel/editorial_flow_cost.py)也要分开。

若考虑把领号地点移到首段，可用[独立比较](../apps/marketing/easel/improvement_trials.py)评估候选版本，再由[账号包发布记录](../apps/marketing/easel/package_releases.py)限定试用范围。比较能说明候选稿在给定标准下的表现。读者问题是否减少，要另看实际发表后的同口径数据。暂停或回退影响后续采用，历史版本及观测仍能查回。

[分级改进](../apps/marketing/easel/rsi_flow.py)将偏好、策略、技能和流程列为 L1 至 L4，可在明确授权范围内试用或自动采用[支持的方法](../apps/marketing/easel/rsi_methods.py)。代码、权限、插件与数据结构变更进入 L5 提案，评价标准或实验方法变更进入 L6。两类提案都交给独立人员决定，记录批准也不会直接修改系统代码。

## 存储与恢复

业务状态分散在不同介质中。DSH 保留会话和执行事件，经营目录中的 SQLite 数据库和文件保存账号、工作、流程、调度与观测，输出目录保留稿件、成品、发布回执和日历。具体位置与命令见[运行和备份指南](operations.md)。

**正常重启后**，按原账号打开任务总览，找出原稿修订、运行或发布操作。先看已持久化的最后结果，再决定是否继续。若页面仍开着旧稿，先核对当前代次与版本。

**从归档恢复时**，停止写入并使用独立归档。[恢复模块](../apps/marketing/easel/recovery.py)按共同时间点组织快照和校验，在新目录恢复。[写入保护](../apps/marketing/easel/recovery_fence.py)与[外部操作核对](../apps/marketing/easel/effect_recovery.py)用于处理备份之后可能已经发生的提交。核实原实例的写入权、未结请求、实际账号和恢复目标后再接管。浏览器登录与授权材料须另行核实。

要在本地观察这套机制的一小部分，运行[图书馆离线案例](../examples/README.md)。案例只创建馆讯和亲子共读两份示例稿，重开服务后查回原编辑结果，分别导出人工交付包。影像短片、真实平台回执和运营效果不在该案例中。
