---
name: mindmap
description: 用于把文章、笔记或提纲整理成可离线打开的思维导图。根据原文梳理根主题和各层子节点，按标题及缩进列表生成独立 HTML，逐层核对父子关系和文字完整性。具备本地浏览器环境时可额外导出 PNG。
layer: produce
---

# 离线思维导图

按原文建立一个根主题，用 Markdown 标题和列表表达从属关系。每项只放一个明确主题，保留定义及限定条件。默认带 --offline。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/mindmap.py make --input outline.md --offline --output map.html
```

离线核对根节点、父子关系和末级文字。需要静态副本时在已安装 Chromium 的环境加 --png 并检查文件。
