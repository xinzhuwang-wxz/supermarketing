<p align="center">
  <img src="apps/marketing/web/frontend/src/assets/mark.svg" alt="" width="68" height="68">
</p>

<h1 align="center">SuperMarketing</h1>

<p align="center"><strong>人和 AI Agent 共同经营多个内容账号的开源系统</strong></p>
<p align="center">在本地管理素材、协作创作、追踪交付，用读者反馈改进下一轮运营。</p>

<p align="center">
  <a href="https://xinzhuwang-wxz.github.io/supermarketing/"><strong>设计与技术文档</strong></a> ·
  <a href="#设计理念">设计理念</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#快速开始"><strong>快速开始</strong></a> ·
  <a href="docs/playbook.md">运营指南</a> ·
  <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="LICENSE"><code>Apache-2.0</code></a> &nbsp;
  <a href="docs/channels.md"><code>10 个平台</code></a> &nbsp;
  <a href="docs/skills.md"><code>108 项通用技能</code></a>
</p>

## 设计理念

一篇教程发出后，读者留言说“第二步看不清”。编辑翻遍拍摄素材，终于从视频里截到一张能看清手部动作的近景。一个月后，另一个账号做类似的教程，又花了半天找图。

**下一次，能不能在拍摄之前，就把这个镜头列进清单？**

我们认为，内容经营有两个时间尺度。今天要交出一篇对读者有用的作品。几周后，团队还要能回到这批作品，判断哪些选题值得继续、哪些环节总在返工、下次拍摄最值得多花十分钟的是哪个镜头。

SuperMarketing 把这两种工作放在一起。即使换了编辑、模型或工作流，接手的人仍能查清当时为什么这样选、最后交了哪一版、读者如何回应。下面三个设计选择贯穿整个项目。

- **账号积累经验，Agent 按需工作。** 每个账号都有自己的受众、目标、风格、案例和授权范围。一次研究可以服务多个账号，同一个账号也可以把不同工作交给不同的 Agent。
- **目标保持稳定，计划可以改变。** 目标是交出一组读者能照着做的图卡。至于裁切原图、从视频取帧，还是请人补拍，要等看过材料才能决定。
- **作品和方法分别演进。** 编辑给今天的稿子换了一张图，这次选择先留在作品记录里。要把它变成以后每篇教程的选图规则，需要再做比较、试用，并保留回退的办法。

## 系统架构

工作台、Agent 对话和工作流画布共享账号、工作项、素材和作品版本。三个入口调用同一套业务服务。**每类记录由一个模块负责维护，其他模块引用同一份记录。**

```mermaid
flowchart TB
    W["工作台"] --> S["共享业务服务<br/>账号 · 版本 · 权限"]
    A["Agent 对话"] --> S
    F["工作流画布"] --> S
    S --> O["经营<br/>账号与目标"]
    S --> K["知识<br/>事实与素材"]
    S --> D["决策<br/>机会与分配"]
    S --> E["执行<br/>制作与交付"]
    S --> I["改进<br/>评估与试用"]
    O & K & D & E & I --> R[("业务记录与版本")]
    classDef entry fill:#edf3ff,stroke:#7796ca,color:#1f3b60
    classDef core fill:#11594e,stroke:#11594e,color:#fff
    classDef domain fill:#e5f5f0,stroke:#559d8d,color:#154c41
    classDef system fill:#f7f8fb,stroke:#8a9aae,color:#263f58
    class W,A,F entry
    class S core
    class O,K,D,E,I domain
    class R system
```

这五项职责可以在一台机器上协作。以那篇教程为例，不同模块需要回答不同的问题。

| 各模块要回答的问题 | 保留的业务依据 |
| --- | --- |
| **[经营](apps/marketing/easel/account_packages.py)**<br/>这份教程写给谁？读者看完要会做什么？ | 账号包、活动目标、交付要求与授权范围 |
| **[知识](apps/marketing/easel/asset_knowledge.py)**<br/>原片里哪几秒能看见这个动作？哪些账号可以用？ | 原件版本、时间段、画面标注与使用条件 |
| **[决策](apps/marketing/easel/work_allocation.py)**<br/>现有画面够不够？该先做哪几份内容？ | 候选方案、取舍理由、制作预算和审核余量 |
| **[执行](apps/marketing/easel/work_runs.py)**<br/>哪个镜头进了哪一版？这份作品交到哪里了？ | 计划修订、实际用料、审核版本和渠道回执 |
| **[改进](apps/marketing/easel/improvement_trials.py)**<br/>把近景写进拍摄要求，能否减少下一轮返工？ | 可比较的样本、试用结果、适用范围和回退版本 |

**可以共享观察，判断要带上用途。** 原片第 12 到 18 秒拍到了手部动作，这条标注可以复用。同一个镜头用于品牌故事，编辑要看构图和气氛。用于操作教程，则要看动作是否清楚。各账号还要分别核对使用许可，保留各自选用的片段、成品版本与交付记录。

### 账号、工作和会话为什么要分开

DeepSeek Harness（DSH）负责 Agent 会话、子任务、工具调用和定时投递。SuperMarketing 保存工作目标、计划、成果、审批和渠道回执。等待补拍时可以结束当前会话。新材料到达，编辑或另一个 Agent 仍能从原任务继续。

| 业务记录 | 它如何随工作变化 |
| --- | --- |
| [工作项](apps/marketing/easel/work_allocation.py)<br/>`workId` | 记录为谁做、要交什么、怎样算完成。目标或独立交付物改变时另建工作项。 |
| [运行](apps/marketing/easel/work_runs.py)<br/>`runId` | 固定本次采用的主要输入、账号包和方法版本。主动改用另一套主要材料或方法时另起一轮。 |
| [计划修订](apps/marketing/easel/work_run_plan.py)<br/>`planRevision` | 说明本轮的步骤、顺序和依赖。发现缺件、改用其他工具或需要等待时修订。 |
| [上下文清单](apps/marketing/easel/node_context.py)<br/>`manifestId` | 按步骤记录实际读过的资料。研究时用到的原文、制作时选中的片段和审核时引用的规则都能查到。 |

**快照解释当时用了什么，当前授权决定现在还能做什么。** 例如，旧稿保留它引用过的照片版本。照片的使用许可撤回后，再次交付就要重新核对。

**账号数和同时执行的任务数可以分别增长。** 系统从账号目录中筛出适合这次选题的候选，再根据时效、预算和编辑能审完的工作量安排制作。模型、浏览器和渲染资源按任务分配，空闲账号照常保留经营记录。

[系统全景与五个业务领域](https://xinzhuwang-wxz.github.io/supermarketing/#/system-map) · [数据归属与源码地图](docs/architecture.md)

## 人和 Agent 如何协作

人和 Agent 都可以发起、接手和完成工作。**协作围绕同一份作品展开，权限可以细到一篇稿。** 编辑可以委托 Agent 为指定稿件补上出处，同时自己修改正文。改稿、调用外部服务和向渠道提交分别授权。

[![任务总览中，编辑从待办进入当前账号的稿件，核对封面、正文图和审核状态](docs/assets/workspace.png)](docs/assets/workspace.png)

| 协作入口 | 下一位接手者能看到什么 |
| --- | --- |
| **工作台**<br/>安排工作、编辑和审批 | 选定的账号、具体版本、排期和待办 |
| **Agent 对话**<br/>研究线索、核实来源、提出修改 | 引用的段落、图片或视频时段，以及修改建议和依据 |
| **工作流画布**<br/>编排和试跑常用方法 | 流程版本、各步产物和需要人工决定的问题 |

假设编辑和 Agent 都从第 3 版开始改稿。编辑改了活动日期，Agent 补了公告原链，两处独立修改可以合并。若双方写下了不同的日期，工作台会把原文、当前稿和候选稿留在一起，交给编辑裁决。

[![稿件工作室，可直接编辑排好的文章、移动段落和配图、打开原稿及版本记录](docs/assets/studio.png)](docs/assets/studio.png)

<p align="center"><em>在排好的文章里直接改字、移动段落和图片。打开版本回看，可对照原稿和终稿，或只看文字变化。</em></p>

<details>
<summary>查看手机上的稿件预览</summary>

<p align="center"><img src="docs/assets/work-mobile.png" width="300" alt="手机上核对活动报名长文和方位图"></p>

</details>

### 工作流定义方法，计划说明这一轮怎么做

画布上可以自由摆放节点，用连线表达依赖，用分支和人工确认决定何时继续。保存草稿、试运行和启用版本是三个独立操作。新版本启用后，旧运行仍能查到它采用的那一版。

[![工作流画布，将采访手记整理、人工确认和送入待审稿库连接起来](docs/assets/workflow.png)](docs/assets/workflow.png)

以一次图书馆活动为例。馆讯、亲子共读、影像社团共用访谈和公告，分别制作报名长文、教程图卡和现场短片。缺一张落笔的近景，只有图卡需要等。若主办方改了活动日期，三个账号都要核对引用了旧日期的版本。**判断哪些成果可以沿用，取决于它们实际用了哪些输入。**

**完成取决于约定要交出什么。** 如果任务是准备待审稿，稿库里应当能打开正文和配图。如果目标是公开发表，就还要核实平台上的作品。定时投递、运行完成、稿件入库、平台存稿和公开发表分别留有记录。提交后断线，先查原操作的结果，避免重复提交。

[从一条公告到一篇待审稿](https://xinzhuwang-wxz.github.io/supermarketing/#/editorial-desk) · [跟着三个账号完成一周的运营](docs/playbook.md)

## 系统如何改进自己的工作方法

我们把系统利用工作结果改进自身方法、再用后续工作检验改动的过程称为**递归式自我改进（RSI）**。一次高阅读量或一次编辑修改，首先是一条值得调查的线索。

回到开头的例子。同一句读者反馈，可能指向两种完全不同的改进。

```mermaid
flowchart LR
    Q["读者反复反馈<br/>第二步看不清"] --> A{"原片里有<br/>清晰近景吗？"}
    A -->|有| S["改选材方法"]
    A -->|没有| P["改拍摄清单"]
    S --> B["用同一批原片<br/>盲评选图结果"]
    P --> C["跟踪后续拍摄<br/>记录漏拍与返工"]
    classDef start fill:#11594e,stroke:#11594e,color:#fff
    classDef choice fill:#edf3ff,stroke:#7796ca,color:#1f3b60
    classDef task fill:#e5f5f0,stroke:#559d8d,color:#154c41
    class Q start
    class A choice
    class S,P,B,C task
```

**先约定怎样比较。** 例如，比较两种选图方法，可以让它们处理同一批原片。固定任务、评价标准和预算，隐藏方法名称，再请编辑判断动作能否看清、图片是否可用，同时记录返工时间与费用。验证拍摄清单则要等下一批素材回来，核对关键镜头的覆盖和补拍次数。

制作更快和读者更容易看懂是两个结论。前者看制作记录，后者要回到实际发表的作品，在相同时间窗和统计口径下观察读者反馈。缺失的数据保留为空。证据不足时继续使用原方法。

| 改进层级 | 生效方式 |
| --- | --- |
| L1 记忆与偏好、L2 内容策略、L3 技能、L4 工作流 | 可为已支持的方法授权自动试用、采用或回退，并限定账号、轮次、时限、预算和质量条件 |
| L5 系统能力、L6 评价与试验方法 | 独立人员审核具体版本。批准意见单独记录，代码部署和权限变更另行处理 |

试用只影响选定范围内的新工作。质量下降或超出预算时，可以暂停或回退。历史作品保留实际采用的方法版本。改变写作方法不会扩大账号的发布权限，修改评分规则本身也需要单独审批。

[从作品反馈到独立盲评、试用与回退 →](docs/methods.md)

## 快速开始

准备 **Python 3.12**、**Node.js 24.9 或更高版本**、匹配的 Node 开发头文件和本机编译工具。首次安装需要联网。克隆本仓库或从 **Code → Download ZIP** 下载解压，在项目根目录执行以下命令。

```sh
PYTHON=python3.12 ./setup.sh --check
PYTHON=python3.12 ./setup.sh --skip-browser
apps/marketing/.venv/bin/supermarketing web
```

打开 [本机工作台](http://127.0.0.1:7860/)。默认首页是任务总览。到「选题库」记一条访谈笔记，点「建待审稿」，在「稿件工作室」修改并保存。这个过程无需模型密钥或平台登录。

### 用同一选题生成两份交接包

安装好后可以直接运行离线示例。示例使用虚构资料和模拟审核，无需启动网页或连接渠道。请指定一个尚不存在的输出目录。

```sh
apps/marketing/.venv/bin/python examples/library.py --output library-demo
```

| 输出 | 第二版标题 |
| --- | --- |
| `library-demo/library.zip` | 周六来画声音地图，先到一楼领号 |
| `library-demo/family.zip` | 闭上眼睛，你能画出图书馆吗？ |

分别解压，打开 `article.html`。两篇稿子共用一个选题，各有独立的账号、正文和版本。脚本会重新打开记录，检查手改是否保留、重试是否重复写入、其他账号能否越权读改。[示例与预期结果](examples/README.md)

<details>
<summary><strong>模型、浏览器和音视频环境</strong></summary>

- 在「设置」里用公开样例试聊，再决定哪些材料可以发送给模型。搜索、语音和视频服务按各自配置使用。
- 需要浏览器自动化时，安装命令去掉 `--skip-browser`，或运行 `apps/marketing/.venv/bin/python -m playwright install chromium`。
- 音视频处理需要 FFmpeg 和 ffprobe。PDF 默认在本机解析。选择 MinerU 云解析时会上传该份文件。
- 安装实测环境为 macOS arm64。其他系统的前置条件、启停、独立实例和备份命令见[运行指南](docs/operations.md)。

</details>

## 能力与渠道

随包提供 [108 项通用技能](docs/skills.md)，覆盖发现与研究、策划、写作与多媒体制作、交付、复盘和通用工具。可以从「资料简报」和「主题文章」两种采编方法起步。账号包保存栏目的长期标准，主技能定义本次成果，具体任务可以补充要求。交付时核对实际正文、图片、图位、来源和文件。

支持在 **微信公众号、视频号、小红书、抖音、快手、哔哩哔哩、知乎、掘金、今日头条和 X** 建立经营账号、准备稿件并导出人工交接材料。同一平台可以管理多个账号。

**新工作区默认人工交付。** 在「发布中心 → 渠道条件」按账号核对在线能力。公众号具备相应授权后可以存入草稿箱并查回去向。公开版的抖音路径支持制作、人工交接和本机记录核对。[平台能力与接入条件](docs/channels.md)

## 开发与扩展

工作台使用 React 和 TypeScript，业务服务使用 Python 和 FastAPI。运行记录、业务数据和成品默认保留在本机。接入模型或平台时，相关输入会发送到选定服务。请将密钥、账号登录资料和真实稿件留在自己的环境中。账号切换用于区分业务范围，向多人开放服务前还须配置访问控制与传输保护。

**技能描述方法，工具执行动作，业务服务保管结果。** 新增一个栏目时，可以先定义输入、交付标准和引用的技能。只有需要新的平台动作或处理能力时，才需要扩展工具或服务。

| 想了解或修改 | 从这里开始 |
| --- | --- |
| 业务对象、资料范围和请求归属 | [领域模型](apps/marketing/easel/operating_model.py) · [服务装配](apps/marketing/web/marketing_platform.py) |
| 页面、导航和工作台入口 | [前端](apps/marketing/web/frontend/) · [页面注册](apps/marketing/web/frontend/src/lib/pageNavigation.ts) |
| 智能体、工作流与栏目 | [DSH 插件](apps/marketing/dsh/) · [工作流服务](apps/marketing/easel/skills_flow/) · [扩展指南](docs/extensions.md) |
| 数据与恢复 | [运行和备份](docs/operations.md) · [数据安全与问题报告](SECURITY.md) |

欢迎提交可复现的问题，分享工作流、技能或代码改进。请使用虚构或已获授权的材料，并说明修改前后用户能观察到的差异。[参与贡献](CONTRIBUTING.md)

## 许可与致谢

SuperMarketing 采用 [Apache License 2.0](LICENSE)。项目使用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的会话与工具运行时，沿用了 [ZJU-REAL/Easel](https://github.com/ZJU-REAL/Easel) 的内容生产能力。上游代码、素材与第三方组件保留各自的许可和署名，详见 [NOTICE](NOTICE) 和[第三方说明](docs/third-party.md)。
