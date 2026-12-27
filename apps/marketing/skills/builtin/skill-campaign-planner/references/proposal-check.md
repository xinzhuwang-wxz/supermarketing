# 交付前核对排期与报价

把已确认条件写入 brief.json，把建议写入 plan.json。两者分开保存。不能为通过校验修改用户条件。金额以整数分计，精确分完用 `exact`，仅限定最高金额用 `ceiling`。固定报价放在 `fixedCosts`，名称与候选费用逐项对应。

下例是演练数据。没有排期限制可省略排期整组，未给预算可省略预算整组。排期按平台逐篇计数，同一篇发到两个渠道计两篇。周起点 `monday` 表示自然周，`campaign` 表示从活动首日每七天一组。用户未说明时按自然周并在交付中写明假设。

`brief.json`
```json
{"start":"2026-12-01","end":"2026-12-14","weeklyLimit":2,"weekStart":"monday","platforms":["公众号","小红书"],"budgetCents":50000,"budgetMode":"ceiling","fixedCosts":{"插画":20000}}
```

`plan.json`
```json
{"posts":[{"date":"2026-12-03","stage":"预热","platform":"小红书","title":"制作过程"}],"costs":[{"item":"插画","cents":20000}]}
```

在工作区运行 `python skills/shared/scripts/proposal_check.py --brief brief.json --plan plan.json`。成功后直接采用输出表格，失败则修改候选后再核算。只输出建议，不写日历或创建发布任务。另行核对跨项目排期冲突、素材授权、约定交付物和实际执行情况。
