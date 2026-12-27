# 参与 SuperMarketing

先阅读[架构图](docs/architecture.md)和[运行指南](docs/operations.md)。分支从干净的源码副本创建。请勿把真实账号、运营日志、浏览器资料、第三方成品或团队私有工作方法放入贡献。

## 安装前

在仓库根目录执行下列命令。发布检查针对干净的源码树，请在安装依赖之前运行。测试使用合成样例，不需要平台账号。

```sh
python3.12 -I -B tools/test_check_release.py
python3.12 -I -B tools/check_release.py .
```

可以使用 `--deny-file` 传入仓库之外的 UTF-8 文件，每行一个只属于你自己环境的标识。检查工具不会打印原始值。

## 开发与验证

```sh
PYTHON=python3.12 ./setup.sh
apps/marketing/.venv/bin/python -B tools/skills.py --check
apps/marketing/.venv/bin/python examples/library.py
(
  cd apps/marketing
  .venv/bin/python -B scripts/validate_skills.py
  .venv/bin/python -B scripts/validate_skill_commands.py
  .venv/bin/python -B scripts/validate_document_paths.py
  .venv/bin/python -B -m pytest -q
  npm --prefix web/frontend run lint
  npm --prefix web/frontend run build
)
```

使用单独的 HOME、运行目录、经营目录与输出目录跑测试，避免访问日常工作区。首次提交前请在工作台从同一个任务查回改动结果。界面变更同时验证桌面和窄屏，注意触控、焦点、切号和浏览器返回。

- 业务逻辑写在 `apps/marketing/easel`。每项写入带上对象、适用版本和请求编号。增加正向用例与一次重复、冲突或撤权反例。
- Web 负责参数、身份和适配器装配。新增入口沿用现有范围校验，读回操作保持无外部写入。
- 新增技能时写明触发场景、输入、可操作步骤和交付条件，再运行 `apps/marketing/.venv/bin/python -B tools/skills.py` 刷新目录。
- 依赖和媒体变更须说明用途、来源、许可和替代方案。提交应用代码时保留原作者声明及各自许可。

## 更新设计与技术文档

在线阅读和离线文件共用[一套章节与插图](handbook/README.md)。在 `handbook/pages/` 修改正文，导航与导语在 `handbook/catalog.json`。从仓库根目录运行 `python3 -B handbook/build.py`，再运行 `python3 -B handbook/build.py --check`。请把章节和生成的 `docs/index.html` 一起提交。界面示例使用虚构资料，替换插图时同步核对图注和操作步骤。

## 提交说明

说明使用者遇到的问题、修改影响、实际验证和剩余限制。可附合成数据的操作步骤或屏幕截图。请确认你有权按 [Apache License 2.0](LICENSE) 提交自己的原创贡献。保留第三方声明，修改上游文件时显著标注改动，新增第三方材料时一并写明来源与许可。
