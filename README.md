# SuperMarketing

**把一次内容制作变成能复盘、能复用的逐号经营流程。**

同一商品、同一批素材，可以服务多个平台和账号。每个账号有自己的受众、表达方式、交付限制和效果窗口。SuperMarketing 把这些规则做成可审阅的版本，让团队能追溯某条作品用了什么方法、为什么会交付给这个账号，以及下一次应该改哪里。

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/operating-loop-mobile.svg">
  <img alt="同一批素材分配给品牌号与教程号。两条作品各自制作和审稿，实际作品与反馈进入下一轮。" src="docs/assets/operating-loop.svg">
</picture>

[快速体验](#快速体验) · [设计与工作流](docs/architecture.md) · [发布范围](#当前公开范围) · [贡献](CONTRIBUTING.md)

## 当前公开范围

这是 **SuperMarketing Core 0.1**，可独立运行的 Python 核心预览。它包含原工作台的经营账号目录、版本化账号包、矩阵读模型和人工审稿交付。

| 可以运行 | 能核对的结果 |
| --- | --- |
| 建立经营账号 | 同平台的两个账号各有独立身份。一致的创建请求重试返回原账本结果 |
| 候选账号包与生效 | 候选保存后保留原生效版。显式激活只更新指定账号，旧版本仍可读取 |
| 查看账号矩阵 | 按页读取账号及经营状态，检查不同账号是否各自持有配置 |
| 输出人工交付 ZIP | 审核确认后打包文案与选中的本地媒体，清单可记录所属经营账号 |

[设计与工作流](docs/architecture.md) 说明素材路由、逐号制作和作品反馈如何组成经营流程。命令示例使用合成数据，在本地直接运行。

## 快速体验

需要 Python 3.11 或较新版本。克隆本仓库后，在仓库根目录执行。

```bash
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
