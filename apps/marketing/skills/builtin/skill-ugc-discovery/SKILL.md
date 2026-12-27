---
name: skill-ugc-discovery
description: 从用户反馈中发现真实使用场景和内容线索。当用户想挖掘品牌体验、常见疑问或原创案例时，按获准样本去重归类，交付匿名案例摘要、反例与跟进问题。未授权素材仅留线索，不自动联系作者。
layer: discover
---

# 用户内容发现

在获准使用的反馈样本中发现使用场景、疑问和可跟进的原创内容。

1. 确认品牌或主题、平台、关键词与排除词、语言、检索窗口和授权边界。按已有导出或允许检索的公开材料建立清单，记录匿名作品编号、原始出处、日期与检索词。
2. 去除转载和广告，保留排除数量。按场景、体验、问题和改进建议标记，多标签需注明重叠。按唯一作品数报告发现，给出典型案例摘要和反例。
3. 交付关键词与平台范围、发现、互动建议。逐条列跟进问题、授权状态、可使用渠道、期限和需人工确认的事项。未授权素材只记录线索，禁止复制或自动联系作者。

## 复核

核对去重样本、用途和授权范围。移除身份信息与超范围引用，保留待确认项。仅处理获准使用的材料，报告用匿名标识。外部检索、账号访问、外发和付费需另获授权。

## 在本地核对样本

用 `python skills/builtin/skill-ugc-discovery/scripts/local_review.py input.json` 输出内审文本。simulation 标明是否为虚构演练。samples 用匿名编号关联已脱敏原句，proposals 按相同编号填写 idea、evidenceNeeded、evidenceCheck。references 可填写匿名 label、不含参数的公开 HTTPS 页面 url 及所见画面 observation。

确有许可时才按编号在 permissions 中填写原句 quote、原链接 url、subject（原句或素材）、范围 scope、核对依据 evidence 及 confirmed。只适用于已核对的用途。移除联系方式和私信内容。
