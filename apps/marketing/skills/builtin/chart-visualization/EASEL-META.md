<!-- Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms. -->
# Easel SKILL 元数据

| 字段 | 值 |
|------|-----|
| **SKILL 名称** | chart-visualization |
| **所属层** | produce |
| **来源生态** | AntV（蚂蚁集团数据可视化） |
| **上游 API** | https://antv-studio.alipay.com/api/gpt-vis（gpt-vis 服务） |
| **参考仓库** | https://github.com/antvis/GPT-Vis |
| **功能描述** | 默认离线生成分类对比或折线图 PNG 与 HTML 原始值表。已授权的公开托管走 AntV 远程 API，覆盖 25+ 类型 |
| **本地入口** | `scripts/local_chart.py` 与共享离线渲染和文件写入脚本 |
| **自包含** | 本地使用 Playwright Chromium，远程使用 curl |
| **profile_aware** | false |
| **备注** | 2026-07-23 Wave4 去冗余：新增「与其他图表 SKILL 的区别」小节，划清与 infographic（本地信息图/GIF）、data-report（整页报告）的机制边界 |

> 收录时间: 2026-07-23
> 用途: 数据 → 单张静态图表图片

## 致谢

远程托管能力基于 AntV 开源生态（antvis）与其 GPT-Vis / gpt-vis API 服务，特此致谢。本机图表直接生成静态 SVG 和 HTML，并离线渲染为 PNG。未复制上游代码。
