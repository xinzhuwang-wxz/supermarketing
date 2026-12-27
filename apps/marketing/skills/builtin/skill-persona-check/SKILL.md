---
name: skill-persona-check
description: 逐句审查稿件与指定画像是否一致。当用户担心语气、定位或内容偏离账号风格时，对照同一版本的画像规则与稿件原文，交付分维度评分、引文和修改建议。画像缺失时列待核项，评分不授予发布权。
layer: publish
---

# 稿件与画像一致性

锁定账号、画像版本与稿件版本。缺少画像时只列待确认项。逐一比较定位与内容赛道、受众、遣词和已确认禁区。记录对应画像规则和原稿短引，附最小修改建议。证据不足的维度单列待核，无法判定整体时退回补件。

完整报告交付一个 JSON 文件。dimensions 数组每项含唯一 dimension、原文对照 evidence、status（aligned 或 drifted）及数值 score。各项和 overall_score 均为 0 到 100 分，说明扣分理由。summary 写主要依据和建议，verdict 取 consistent、minor_drift 或 major_drift。总分用已评项均值，若“定位与内容赛道”低于 40 分，总分封顶 59 且判 major_drift。

可在营销应用目录用 `python skills/shared/scripts/persona_gate.py check --score 80` 将示例分替换为实测总分，获取提醒等级。评分不授予发布权，稿件或画像变化后重新比对。
