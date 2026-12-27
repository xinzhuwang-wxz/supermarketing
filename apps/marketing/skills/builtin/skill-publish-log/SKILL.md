---
name: skill-publish-log
description: 按原操作编号查回或补录本地发布记录。用于核对作品标题、平台、公开链接和登记时间，回读记录版本并与授权账号的外部回执对照。缺回执时标记待核，同号冲突交人工处理，不重复投递。
layer: attribute
---

# 发布记录回查

登记本地发布线索并按原操作编号回读，供作品归因核对。

1. 优先按原操作查回。营销项目下执行 `python skills/builtin/skill-publish-log/scripts/log.py lookup --operation-id OP`，替换真实编号。日历会转交部分已发布记录，转交时间和实际发布时间分列。
2. 补录已核实的记录时用 `record --platform P --title TITLE --profile PROFILE --url URL --operation-id OP --skill-source manual`。可加 --type 和 --tags。使用无令牌的公开作品链接。保留输出目录 publish-log.sqlite3 返回的编号、版本及登记时点。无原操作编号时自动分配新编号，先核实未重复登记。
3. 按原编号再次查询，将标题、平台、资料标识和链接与授权账号的外部回执对照。资料标识不能代替账号身份。缺失回执时标为待核，不重发。此账本仅记录线索，无法替平台确认上线状态。

## 复核

逐笔核实原操作与外部回执。同号内容冲突时保留旧版本并转人工核对。仅处理获准使用的材料，报告用匿名标识。外部检索、账号访问、外发和付费需另获授权。
