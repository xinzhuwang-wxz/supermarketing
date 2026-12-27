# 许可及来源

SuperMarketing 原创贡献按 [Apache License 2.0](../LICENSE) 提供，可用于个人或商业项目。再分发时请遵守第 4 节，包括随附许可证、标明文件修改和保留适用的版权及归属声明。详见[项目声明](../NOTICE)。

## 第三方来源

| 来源 | 本仓库包含的内容 | 许可与记录 |
| --- | --- | --- |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/tree/39163dd30f703a79079e2d2446545cff3c453738) | DSH CLI、Web、包、原生构建及适配修改 | [MIT](../LICENSES/DSH-MIT.txt) 及[上游第三方声明](../THIRD_PARTY_NOTICES.md) |
| [Easel](https://github.com/ZJU-REAL/Easel/tree/9eaec64a35858405dedacf8ab2627b53fe65b467) | 营销应用、界面、通用技能和脚本的基础实现 | [Apache 2.0](../apps/marketing/LICENSE) 与[变更说明](../apps/marketing/NOTICE) |
| [xiaohongshu-mcp](https://github.com/xpzouying/xiaohongshu-mcp) | Easel 沿用的部分小红书工作流程与选择器 | [许可原文](../apps/marketing/skills/shared/LICENSE-xiaohongshu-mcp.txt)与[来源说明](../apps/marketing/skills/shared/NOTICE.md) |
| [Simple Icons](https://github.com/simple-icons/simple-icons/tree/16.16.0) | 部分平台识别图标 | 集合采用 CC0，各品牌商标归原权利人。[标识使用说明](https://github.com/simple-icons/simple-icons/blob/develop/DISCLAIMER.md) |
| [SVG Diagram Drawer](https://github.com/AkatQuas/svg-diagram-drawer-skill/tree/6b4df063ab5ab6f171ec038ae0bacbfc418ac77a/examples) | 设计与技术文档的架构图、流程图及时序图使用了改编的 SVG 模板 | [文档模板](../handbook/shell.html)及生成的文档保留 AkatQuas 的 MIT 许可原文。 |

## 依赖与再分发

源码包不带已安装的 npm 或 Python 依赖、浏览器、模型权重、账号材料和运行输出。安装时按 [宿主锁](../pnpm-lock.yaml)、[前端锁](../apps/marketing/web/frontend/package-lock.json) 和 [Python 版本清单](../apps/marketing/requirements-lock.txt) 解析。操作系统工具、模型、平台、字体和用户素材各有使用条件。

重新打包二进制或容器前，应按交付平台核对实际载入的组件。例如 [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) 提供 AGPL 和商业许可选项。媒体库可能包含单独许可的编解码器，浏览器与模型也可能另有署名、分发或使用条件。第三方使用条件由提供方决定。

分发改版时可以在构建前指定 `VITE_SUPERMARKETING_SOURCE_URL`，填入能取得对应源码的公开 HTTPS 地址。建议指向与当前版本对应的发布页。随包许可和源码入口在「设置 → 高级设置 → 关于 SuperMarketing」。发布前对源码包本身重新执行[发布检查](../CONTRIBUTING.md)，排除业务数据和凭据。
