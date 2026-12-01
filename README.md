# SuperMarketing

[![CI](https://github.com/xinzhuwang-wxz/supermarketing/actions/workflows/ci.yml/badge.svg)](https://github.com/xinzhuwang-wxz/supermarketing/actions/workflows/ci.yml) · Python 3.11+ · [Apache 2.0](LICENSE)

**面向多平台内容团队的逐号经营系统。** 团队可以共用一次拍摄和一组商品事实，同时为品牌号、教程号和测评号分别维护受众、制作方法和审稿要求。

[快速体验](#快速体验) · [示例输出](#示例输出) · [交付物](#交付物里有什么) · [Python 用法](#在-python-中使用) · [系统设计](docs/architecture.md)

![SuperMarketing 系统架构：运营信号进入机会路由，依据账号包分配工作；逐号制作后审核交付，作品反馈用于验证规则，素材缺口形成补拍任务。](docs/assets/system-architecture.svg)

**图 1｜从经营信号到下一轮制作。** 路由先判断素材适合哪些账号，再按预算和审稿时间选择本轮作品。每条执行分支采用自己的账号包版本。交付后，实际成稿与效果归回原账号，供下一轮验证规则或安排补拍。

## 为什么按账号组织工作

假设团队周三只有半天拍摄时间，一件衬衫要给三个号做内容。品牌号需要面料细节，教程号需要坐下再起身的穿搭镜头，测评号还在等洗后对照样。商品规格可以共享，证据、读者问题和交付时间却各不相同。

在 SuperMarketing 的设计里，运营可以把面料特写交给品牌号，把缺少的动作列入教程号的补拍单，等对照样到齐再安排测评。下一轮复盘时，团队能沿着作品找回当时采用的账号规则，决定继续沿用哪种做法。

## 今天可以用它做什么

本仓库发布 **SuperMarketing Core**。它提供可嵌入现有 Python 工作流的本地账号与交付模块。上图展示完整产品架构，下表列出本版可直接调用的能力。

| 运营动作 | Core 怎样处理 | 你能拿到什么 |
| --- | --- | --- |
| 在同一平台建立多个账号 | 给每个经营账号分配独立身份，相同命令重试时复用原结果 | 账号 ID 和目录记录 |
| 为某个账号试写新规则 | 先保存候选版本，审核后显式激活 | 可回读的历史版本和当前生效版本 |
| 做跨账号巡检 | 分页读取本地经营矩阵 | 账号列表、总数及已有经营状态 |
| 把已审稿件交给发布同事 | 将账号归属、文案、标签和选定媒体打包 | 可直接移交的 ZIP 与机器可读清单 |

## 一个账号包里有什么

账号包是逐号维护的制作说明。**受众**决定写给谁，**规则与偏好**描述怎样表达，**正例与反例**记录编辑判断，**交付策略、上限与度量窗口**约定怎样交稿和观察结果。

例如，教程号可以把“封面先展示最终效果”保存为候选规则。运营可以先读取候选，再将它设为生效版。品牌号继续使用自己的版本。对于一批需要同时调整的账号，账号包支持冻结目标和起始版本，再逐项应用改动。[账号包实现](src/supermarketing/account_packages.py)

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

## 示例输出

下面是上面演示脚本的一次完整输出。两个账号都在 Bilibili，创建命令重放后目录仍有两个账号；教程号采用了新受众，测评号保留初始版本。

```json
{
  "handoffStatus": "ready_for_manual_submission",
  "accountCount": 2,
  "createReplayReturnedSameAccount": true,
  "accounts": [
    {
      "name": "Demo Learning Studio",
      "platform": "bilibili",
      "activePackageVersion": 1,
      "audience": "First-time learners looking for step-by-step tutorials"
    },
    {
      "name": "Demo Review Studio",
      "platform": "bilibili",
      "activePackageVersion": 0,
      "audience": ""
    }
  ]
}
```

## 交付物里有什么

一份人工交付包对应一条已确认审核的内容。发布同事可以直接读取标题和正文，工程系统可以读取清单核对账号、目标平台和交付状态。

| ZIP 文件 | 用途 |
| --- | --- |
| `title.txt`、`body.txt`、`tags.txt` | 对应平台编辑器里的标题、正文与标签 |
| `manifest.json` | 保存平台、导出时间、审核标记、媒体路径和调用方提供的账号 ID |
| `media/` | 收纳本次选中的本地图片或视频 |
| `使用说明.txt` | 提供对应平台的人工提交说明 |
| `article.html` | 公众号交付包附带的文章排版预览 |

## 在 Python 中使用

已经有内容库或审稿工具的团队，可以直接接入交付函数。下面的代码把一条**已经审过**的示例稿件写到当前目录，打印生成的 ZIP 路径。

```python
from pathlib import Path
from supermarketing.manual_publish import build_package

archive = build_package(
    outputs=Path("outputs"),
    platform="bilibili",
    title="通勤衬衫的三个选购细节",
    body="先看领型，再看肩线，最后检查坐下时的活动余量。",
    tags="通勤穿搭",
    media=[],
    reviewed=True,
    account_id="demo-style-account",
)
print(archive)
```

接入实际业务时，将 `account_id` 换成经营目录返回的 ID，`reviewed` 取自你的审稿记录。创建账号、保存候选、激活版本和导出交付包的连续调用见[完整 Python 示例](examples/local_demo.py)。

## 本地数据与配置

演示使用临时 SQLite 目录，运行结束后自动清理。要在自己的程序里跨次使用账号目录，可设置 `SUPERMARKETING_OPERATIONS_DIR` 指向专用数据目录。导出位置由 `build_package` 的 `outputs` 参数单独指定。

```bash
export SUPERMARKETING_OPERATIONS_DIR="$HOME/.local/share/supermarketing/operations"
```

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

## 参与开发

按快速体验安装测试依赖后运行 `python -m pytest`。回归用例覆盖账号目录初始化、重复命令、账号包版本切换及人工交付。提交问题时附上 Python 版本和合成样例，便于维护者复现。[贡献指南](CONTRIBUTING.md) · [问题反馈](https://github.com/xinzhuwang-wxz/supermarketing/issues) · [安全报告](SECURITY.md)

## 许可与致谢

本仓库采用 [Apache License 2.0](LICENSE)。依赖及来源说明见 [第三方声明](THIRD_PARTY_NOTICES.md)。

感谢 [Easel](https://github.com/ZJU-REAL/Easel) 为内容工作流提供灵感。完整工作台使用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 承接模型、工具和会话运行。
