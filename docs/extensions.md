# 扩展指南

图书馆想为「声音地图工作坊」增加一个馆讯栏目。编辑已经有活动通知，只想让系统按固定方法组织材料，并检查是否附有原链。这个需求用一个技能文件和一份栏目声明就能表达。发布渠道、模型服务和工作流执行器都可以保持原样。

## 先确定变更的作用范围

| 想改变的行为 | 归属与实现入口 |
| --- | --- |
| 馆讯长期面向哪些读者、采用哪些例子、每次交稿有什么要求 | [账号包](../apps/marketing/easel/account_packages.py)保存按账号采用的版本。跨栏目共用的要求放在这里。 |
| 某类稿件怎样写，交稿时检查什么 | [技能与生成要求](../apps/marketing/easel/generation_contract.py)读取方法说明、引用材料和结构化条件。可用能力见[技能清单](skills.md)。 |
| 从某类来稿选择栏目、按什么顺序加载技能 | [栏目注册表](../apps/marketing/easel/editorial_profiles.py)读取数据声明，选择已有采编适配器。 |
| 何时分支、等待人确认或交给另一步 | 在[工作流画布](../apps/marketing/web/frontend/src/components/SkillsFlowWorkspace.tsx)编排节点。新执行行为要在代码中注册。 |
| 连接新服务或向外部提交 | 核对[渠道及动作](channels.md)、主体、权限、费用和回执协议。栏目声明仅能选择已支持的执行路径。 |

## 离线练习 · 给馆讯加一个栏目

准备好[运行环境](operations.md)后，从仓库根目录执行下面的命令。示例在临时目录模拟 `skills/editorial/` 的布局，只在当前进程中切换发现目录。它验证登记、来稿匹配和版本检查，不创建账号、启动工作流、调用模型或提交稿件。

````sh
cd apps/marketing
.venv/bin/python -B - <<'PY'
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from easel import editorial_profiles as profiles
from easel import editorial_flow_requirements as rules

column = {
    "id": "library-news",
    "name": "馆讯活动简报",
    "version": 1,
    "source": "library-notice",
    "platform": "wechat-oa",
    "format": "article",
    "adapter": "brief",
    "skills": ["library-news"]
}
method = """# 馆讯活动简报

用活动通知说明声音地图工作坊的参加方式。保留通知原链。

```generation-requirements
[{"kind":"sources","min":1}]
```
"""

with TemporaryDirectory() as tmp, patch.object(profiles, "ROOT", Path(tmp)):
    root = Path(tmp)
    (root / "profiles").mkdir()
    (root / "library-news").mkdir()
    declaration = root / "profiles/library-news.json"
    declaration.write_text(json.dumps(column, ensure_ascii=False), encoding="utf-8")
    skill = root / "library-news/SKILL.md"
    skill.write_text(method, encoding="utf-8")

    selected = profiles.intake_profile("library-notice", "wechat-oa", "article")
    assert selected == column
    config = {"method": selected["adapter"], "profileId": selected["id"]}
    rules.pin(config)
    assert rules.verify(config)
    print("已固定", selected["name"], config["generationProfile"]["version"])

    skill.write_text(method + "写明报名截止日。\n", encoding="utf-8")
    try:
        rules.verify(config)
    except ValueError as error:
        print(error)
    else:
        raise AssertionError("旧配置意外接受了新的技能内容")
    skill.write_text(method, encoding="utf-8")
    assert rules.verify(config)
    print("原版校验通过")
PY
````

预期看到「已固定 馆讯活动简报 1」、一次版本变化提示和「原版校验通过」。第二次检查中，声明仍写着版本 1，但技能正文已经变化。版本号便于人辨认，文件摘要让执行器能够识别同名文件的变化。练习结束时临时文件自动清理。

## 从练习到可选栏目

1. 在独立开发副本的 [skills/editorial](../apps/marketing/skills/editorial/) 下新建 `library-news/SKILL.md` 和 `profiles/library-news.json`，分别保存示例中 `method` 的文本与 `column` 的 JSON 内容。先核对名称和来稿路由，保留原有栏目文件。内置示例见[资料简报](../apps/marketing/skills/editorial/profiles/brief.json)与[主题文章](../apps/marketing/skills/editorial/profiles/article.json)。
2. 选择公众号经营账号，在工作流的「栏目」查看可用项与诊断。目录按当前账号的平台过滤，读取时复核绑定代次。找不到栏目时，先检查路由冲突、缺失文件和要求冲突。
3. 预览本号实际要求，检查原链、摘要、图位等条件的来源，再保存流程草稿。这个例子到此为止。试运行、启用、委托和调度各有自己的权限及影响。

[发现逻辑](../apps/marketing/easel/editorial_profiles.py)只读取普通 JSON 文件。单份声明上限为 16 KiB，字段以示例为准，可另加整数 `order` 排序。使用唯一的 `id` 和唯一的 `(source, platform, format)` 组合。重复标识或路由会使冲突项不可用，文件顺序无法解决冲突。来稿省略平台时，匹配到多个平台会要求补全。技能目录名按 `skills` 顺序给出，允许 1 至 32 个且不能重复。声明和技能使用真实文件，避免符号链接。

[采编适配器](../apps/marketing/easel/editorial_flow.py)支持 `brief` 与 `article`。当前流程的[栏目选择](../apps/marketing/easel/editorial_flow_requirements.py)限定公众号图文。基础简报能使用已有材料，主题文章还要核对有效模型与独审要求。新增声明会复用适配器已有的输入处理、写稿和检查逻辑。自由文本中的“写明报名截止日”并不会自动增加专用的日期校验器。

## 哪些变化会影响执行

[生成要求](../apps/marketing/easel/generation_contract.py)从 `SKILL.md`、可选的 `generation.json` 和支持的 `references/` 文件读取内容，每个技能合计上限为 512 KiB。Markdown 的 `generation-requirements` 代码块使用 JSON。选中的主技能、参考技能、账号要求和本次任务共同影响交付条件。检查合并后的缺件与冲突，尤其要区分封面和正文图位。只有亲子共读教程需要手工近景时，把这项要求放到教程适用的范围。

| 变化 | 如何处理 |
| --- | --- |
| 只改栏目顺序 | `release()` 计算声明摘要时排除 `order`，技能摘要仍需相符。 |
| 改声明、方法或引用内容 | 维护者应递增正整数 `version`。系统还会核对声明和所选技能的文件摘要。新执行若与固定版本不符，恢复原版，或核对影响后重新启用并新建运行。 |
| 停用栏目 | 先停相关调度、检查在途运行和委托，再将声明移出发现目录并保留原版文件。声明没有 `enabled` 开关。需要恢复时一并还原声明、技能与引用，复核账号权限。 |
| 恢复已开始的采编 | 先用原运行找回进度。`editorial.collect` 恢复时可按已固定的配置核对，服务还会核对原轮的准入快照或已采集结果，缺失时应恢复原始快照。旧运行保留原输入，已提交的操作按原编号查回。 |

[栏目归档](../apps/marketing/easel/editorial_archive.py)与安装目录分开管理。再次导入相同内容可复用快照。导入变更时要提供当前快照作为基线，旧快照仍保留当时的技能内容。导入动作不会替账号授权。

## 需要写代码时，从注册处开始

- **工作流节点**。[plugins.py](../apps/marketing/easel/skills_flow/plugins.py) 中的 `installed()` 汇集内置节点、片段质量检查和显式列出的扩展。`registry()` 拒绝重复种类和无效的读写声明。写节点必须提供权限与 `preview`。检查预览实现实际会调用哪些服务，尤其是模型、网络和会写入素材的步骤。新增权限还要检查[服务准入](../apps/marketing/easel/skills_flow/service.py)。
- **本地可执行技能**。[flow_skills.py](../apps/marketing/easel/flow_skills.py) 的 `ADAPTERS` 定义允许执行的方法、输入输出和依赖文件。`specification()` 计算版本，`freeze()` 固定选中项，`execute()` 再次核对。仅添加说明文件不会获得任意程序执行权。
- **业务接口与页面**。[Web 装配](../apps/marketing/web/app.py)创建服务，[MarketingPlatform.install](../apps/marketing/web/marketing_platform.py)检查模块名和 HTTP 方法、路径组合。页面从[导航声明](../apps/marketing/web/frontend/src/lib/pageNavigation.ts)和[加载器](../apps/marketing/web/frontend/src/lib/navigationPlugins.ts)接入。服务端仍须检查对象、账号和权限。
- **宿主工具与模型**。[启动器](../apps/marketing/launch.py)组合 [DSH 插件](../apps/marketing/dsh/)。对外调用的模型、授权与预算由运行环境和业务操作决定。用[采编用量记录](../apps/marketing/easel/editorial_flow_usage.py)区分已得到回复、已取得用量和已核对账单。

进一步阅读[采编离线测试](../apps/marketing/tests/test_public_editorial.py)、[要求合并测试](../apps/marketing/tests/test_generation_contract.py)和[画布接手测试](../apps/marketing/tests/test_skills_flow_handoff.py)。修改执行器前，沿[系统架构](architecture.md)核对谁有权确认、断线后从哪里查回，以及原版运行还能否恢复。
