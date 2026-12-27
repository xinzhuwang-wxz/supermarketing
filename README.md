<p align="center">
  <img src="apps/marketing/web/frontend/src/assets/mark.svg" alt="" width="72" height="72">
</p>

<h1 align="center">SuperMarketing</h1>

<p align="center"><strong>让编辑和 AI 助手在同一个工作台经营多个内容账号。</strong></p>
<p align="center">从一条线索开始，分账号改稿，逐版审核，交付后再把读者反馈带回下一次选题。</p>

<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a> ·
  <a href="#试一次双账号交接"><strong>离线示例</strong></a> ·
  <a href="docs/skills.md">能力目录</a> ·
  <a href="docs/architecture.md">架构</a> ·
  <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="LICENSE"><img alt="Apache License 2.0" src="https://img.shields.io/badge/License-Apache_2.0-15594f?style=flat-square"></a>
  <a href="docs/operations.md"><img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-35668d?style=flat-square"></a>
  <a href="docs/operations.md"><img alt="Node.js 24.9+" src="https://img.shields.io/badge/Node.js-24.9%2B-417e43?style=flat-square"></a>
  <a href="docs/skills.md"><img alt="108 general skills" src="https://img.shields.io/badge/Skills-108-5751ad?style=flat-square"></a>
</p>

[![任务总览。左侧切换账号，中间挑选待办，右侧阅读当前版本并进入审核。](docs/assets/workspace.png)](docs/assets/workspace.png)

<p align="center"><em>桌面端并排处理任务和稿件，<a href="docs/assets/work-mobile.png">手机端</a>接着审核同一版。截图使用虚构账号。</em></p>

## 一份活动简报，为什么要建两份稿？

图书馆下周要办声音地图工作坊。馆讯号的读者先问“去哪儿领号”，亲子号的读者想知道“孩子来了做什么”。两个账号共用时间、地点和名额，各有自己的开头、配图与审核记录。临时换了集合地点，编辑需要找出受影响的稿件，保住已经改好的部分，并确认最终交出去的是哪一版。

SuperMarketing 把这件事放在一条可以接手的工作流程里。你可以直接在工作台处理，委托 Agent 修改指定内容，也可以把反复使用的步骤保存成工作流。

| 你要完成的事 | 从这里开始 | 下次回来能找到什么 |
| --- | --- | --- |
| 给不同读者写不同的稿 | 账号、画像 | 账号定位、表达案例、交付要求和生效版本 |
| 把散落的线索变成选题 | 选题库、内容库 | 来源、可用素材、适用范围和关联的作品 |
| 与 Agent 接力修改 | 对话、稿件工作室 | 修改依据、版本差异、未解决的冲突和手改内容 |
| 让团队重复使用一套做法 | 工作流 | 节点输入、运行记录、人工确认点和可恢复的结果 |
| 审完一版再交付 | 发布中心、内容日历 | 审核版本、交接包、排期和独立的渠道回执 |
| 决定下一篇写什么 | 方法改进 | 观察窗口、读者问题、对照结果和可回退的方法版本 |

## 快速开始

在本地克隆仓库或下载并解压源码包，然后进入仓库根目录。建议使用 **Python 3.12** 和 **Node.js 24.11**。安装器会使用项目固定的 pnpm 版本。首次安装需要网络、与 Node 匹配的开发头文件和本机编译工具。

```sh
PYTHON=python3.12 ./setup.sh --check
PYTHON=python3.12 ./setup.sh --skip-browser
apps/marketing/.venv/bin/supermarketing web
```

打开 [本机工作台](http://127.0.0.1:7860/)。在「账号」新建一个经营账号。使用公众号时可先选「仅在本机建档」。到「选题库」记下素材和读者问题，再点「建待审稿」。新工作区从空账号和人工交付开始，手工整理和改稿无需模型密钥。

<details>
<summary>浏览器渠道、音视频制作与其他系统</summary>

- 需要浏览器自动化时，安装命令去掉 `--skip-browser`，或运行 `apps/marketing/.venv/bin/python -m playwright install chromium`。
- 制作音视频还需要 FFmpeg 和 ffprobe。使用外部模型前，请核对服务地址、凭据、费用和素材授权。
- 本版在 macOS arm64 完成了安装实测。Linux 所需工具与 Windows PowerShell 入口见[环境说明](docs/operations.md#环境)。

</details>

## 试一次双账号交接

安装后另开一个终端，在仓库根目录执行下面一条命令。这个例子在临时工作区运行，无需启动网页、接入模型或登录渠道。

```sh
apps/marketing/.venv/bin/python examples/library.py --output library-demo
```

| 账号 | 第二版标题 | 打开成品 |
| --- | --- | --- |
| 河湾馆讯 | 周六来画声音地图，先到一楼领号 | 解压 `library.zip`，打开 `article.html` |
| 亲子共读 | 闭上眼睛，你能画出图书馆吗？ | 解压 `family.zip`，打开 `article.html` |

在 `library-demo/summary.json` 中，两份稿共用选题编号，各有自己的账号和版本。示例会重开记录、重放原请求并核对改动只保存一次。审核为模拟操作，全程没有对外提交。再次运行请换一个新的输出目录。[查看示例和预期结果 →](examples/README.md)

## 工作台实景

| 改好一篇稿 | 保存一套采编流程 |
| --- | --- |
| [![工作室内编辑亲子共读第二版稿件，右侧显示稿件属性](docs/assets/studio.png)](docs/assets/studio.png) | [![七个相连的采编节点与当前节点配置](docs/assets/workflow.png)](docs/assets/workflow.png) |
| 左侧切稿，中间写作，右侧核对配图、引用和修订记录。图中第 2 版仍待审核。 | 打开基础简报模板，查看从来源、写稿、独审到人工确认和入库的七个节点。 |

### 从原件到成片

在「内容库」导入文件，选择要继续处理的原件。素材属于当前账号，交接前可以回看使用的版本。

- **论文图表**　回到 PDF 的指定页框选原图，记录坐标、样本、结论和局限，导出讲解图文或视频。
- **访谈录音**　按字幕时段回听，改正人名和数字，替换一段配音后单独复核受影响的部分。
- **系列短片**　选镜头、改字幕、复用系列设定，遇到中断时沿原作业继续，并核对完成的文件。

## 平台与接入方式

支持在同一平台管理多个账号。微信公众号、视频号、小红书、抖音、快手、哔哩哔哩、知乎、掘金、今日头条与 X 都可以准备人工交接材料。**在线能力取决于具体平台、适配器、账号及当前授权**。例如，公开版的抖音路径支持制作和人工交接。公众号原稿查询与单篇报表需要各自的读取条件。

- 在「发布中心 → 渠道条件」检查当前账号可用的动作。存为草稿、交付完成和公开发表分别记录。[渠道范围与配置 →](docs/channels.md)
- 工作记录默认保存在运行机器。调用外部模型或渠道时，相应输入会发送到所选服务。请将密钥、浏览器资料、真实稿件和私有技能留在自己的环境。[数据与安全 →](SECURITY.md)

在不连接真实账号的情况下，[运行十平台演练](docs/channels.md#隔离演练)可以检查审核、交接、平台受理、断线查回和反馈。

## 文档与扩展

| 我想了解 | 文档 |
| --- | --- |
| 安装、启停、备份和故障恢复 | [运行指南](docs/operations.md) |
| 发现、策划、制作、交付与复盘 | [108 项通用技能](docs/skills.md) |
| 添加账号要求、采编插件和新的工作流 | [扩展指南](docs/extensions.md) |
| 业务服务、数据归属和 DSH 运行时 | [系统架构](docs/architecture.md) |
| 改进功能、报告问题或处理安全漏洞 | [参与贡献](CONTRIBUTING.md) · [安全说明](SECURITY.md) |

## 许可与致谢

SuperMarketing 采用 [Apache License 2.0](LICENSE)。项目基于 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的会话与工具运行时，以及 [ZJU-REAL/Easel](https://github.com/ZJU-REAL/Easel) 的内容生产能力开发。上游代码、素材与第三方组件保留各自的许可和署名。详见 [NOTICE](NOTICE) 和[第三方说明](docs/third-party.md)。
