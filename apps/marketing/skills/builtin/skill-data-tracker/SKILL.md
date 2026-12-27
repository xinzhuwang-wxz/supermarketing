---
name: skill-data-tracker
description: 登记并回查账号指标的本地历史快照。用于持续追踪粉丝数等整数指标随时间的变化。按平台、账号、指标与统计窗口区分序列，记录带时区的观测时点、来源和数值，检查重复与冲突，返回记录编号、时间序列和相邻差值。
layer: attribute
---

# 账号数据追踪

按账号、平台、指标和时间窗记录并回查本地快照。

1. 核对获准导出的账号标识、来源、统计期、采集时间、整数计数和指标口径。绑定或定义更换后分开建账。可在获授权后从共享 account_stats.py 获取支持的账号信息，缺少登录态时用人工导出。
2. 在营销项目下运行 `python skills/builtin/skill-data-tracker/scripts/track.py record --platform P --account A --metric followers --window total --at 2026-01-01T00:00:00+00:00 --value 30 --source export1`，替换示例。window 指可比统计口径，如累计或滚动七天。仅同一序列同一时点完全一致才可重放。
3. 用 `list --platform P --account A --metric followers --window total` 回读时间序列、原来源和相邻差值。保存操作返回的编号。缺测保留间隔，持续累计才可解读为净增量。账本位于输出目录的 account-tracking.sqlite3。

## 复核

按账号与指标查回原值，核对时区和时间间隔。同一时点冲突时保留原记录，查明数据版本后另列修订序列。仅处理获准使用的材料，报告用匿名标识。外部检索、账号访问、外发和付费需另获授权。
