# SuperMarketing

**面向多平台内容团队的逐号经营系统。** 团队可以共用一次拍摄和一组商品事实，同时为品牌号、教程号和测评号分别维护受众、制作方法和审稿要求。

[快速体验](#快速体验) · [系统设计](docs/architecture.md) · [运行示例](examples/local_demo.py)

![SuperMarketing 系统架构：运营信号进入机会路由，依据账号包分配工作；逐号制作后审核交付，作品反馈用于验证规则，素材缺口形成补拍任务。](docs/assets/system-architecture.svg)

**图 1｜从经营信号到下一轮制作。** 路由先判断素材适合哪些账号，再按预算和审稿时间选择本轮作品。每条执行分支采用自己的账号包版本。交付后，实际成稿与效果归回原账号，供下一轮验证规则或安排补拍。

## 用 SuperMarketing Core 做什么

当前可安装版本提供 Python 账号经营与交付模块。你可以为同一平台建立多个经营账号，为其中一个账号试写新的受众或选图规则，审阅后启用，再把确定版本的稿件和素材打成带账号归属的交付包。完整工作台的路由、模型执行和效果回填见上图。

## 快速体验

需要 Python 3.11 或较新版本。在终端执行以下命令。

```bash
git clone https://github.com/xinzhuwang-wxz/supermarketing.git
cd supermarketing
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python examples/local_demo.py
python -m pytest
```

演示创建两个同平台账号，重放一次创建请求，再保存并启用其中一个账号的候选规则。输出会显示账号数量、重试结果、各自的生效版本和交付 ZIP 清单状态。示例结束后会清理临时数据。Windows PowerShell 的激活命令为 `.venv\Scripts\Activate.ps1`。

## 设计里的几个关键决定

- **经营账号与平台授权分开。** 账号包保存内容方法和经营目标。登录、授权范围与外部身份随绑定代次管理。暂时无绑定时仍可准备作品和人工交付。
- **路由要回答“做什么”和“给谁做”。** 先根据素材权利、商品证据和账号规则筛选，再按审稿时间、制作预算、内容重复和窗口选择组合。一个选题可以服务多个账号，也可以延期或转成补拍。
- **从实际作品回到下一轮。** 用已发表版本、人工改动、读者反馈和观察窗口复盘。候选规则需要独立比较和限域试用。下个任务应记录实际采用的版本，团队才能看出变更是否有用。

完整流程如何处理续接、外发核查和有限试用，见[设计与工作流](docs/architecture.md)。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [src/supermarketing](src/supermarketing) | 账号目录、账号包、矩阵和人工交付模块 |
| [examples](examples) | 可独立运行的合成经营场景 |
| [tests](tests) | 账号读取、版本隔离、重试和交付回归 |
| [docs](docs) | 产品设计、状态归属与发布边界 |

## 许可与致谢

本仓库采用 [Apache License 2.0](LICENSE)。依赖及来源说明见 [第三方声明](THIRD_PARTY_NOTICES.md)。

感谢 [Easel](https://github.com/ZJU-REAL/Easel) 为内容工作流提供灵感。完整工作台使用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 承接模型、工具和会话运行。
