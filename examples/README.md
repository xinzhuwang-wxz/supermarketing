# 一份图书馆简报，两个账号的稿件

在项目根目录使用已安装的营销 Python 环境运行。无需启动服务、配置模型或登录平台。

```sh
apps/marketing/.venv/bin/python examples/library.py
```

脚本把虚构的声音地图工作坊简报存入选题库。两个未绑定的公众号各建一份初稿，再用预写的标题和导语改稿。河湾馆讯突出领号地点，亲子共读从孩子能听到什么写起。两版保留同一段活动时间、名额和报名办法。

脚本在同一进程里重新创建应用和会话，从磁盘查回改稿记录，再用原请求重试。终端摘要中，两个 `ideaId` 相同，`accountId` 和 `variantId` 各不相同，`revision` 都停在 2。跨账号读取、改稿和用原请求编号另存不同内容均应被拒绝，否则脚本会报错。

默认只打印摘要，退出时清理临时账号、运行记录、稿件和交接包。要查看成品，可指定一个**尚不存在**的目录，父目录需已存在。

```sh
apps/marketing/.venv/bin/python examples/library.py --output library-demo
```

分别解压 `library.zip` 和 `family.zip`，打开各自的 `article.html` 对照两版文案。用 `summary.json` 的账号编号核对每包的 `manifest.json`。示例仅向打包服务传入模拟审核结果，摘要标为 `review: simulated`。交接包里的 `ready_for_manual_submission` 表示可供人工接手。全程离线，不写入正式人审、排期或发布回执。

维护者可从项目根目录执行回归。

```sh
(cd apps/marketing && .venv/bin/python -m pytest -q tests/test_public_workflow.py)
```
