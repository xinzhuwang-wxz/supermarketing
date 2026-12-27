---
name: comparison-card
description: 用于把多个方案、套餐或产品参数整理为并排对比卡。根据原始资料统一行列、单位和统计周期，保留缺失值及来源，生成固定画幅的独立 HTML 和所需预览图。交付前按行核对方案顺序、价格和适用条件。
layer: produce
---

# 对比卡制作

先按行列出维度、单位、来源、核验日期和各方案原值。不同结算周期不得直接比较，缺失值不得改成零。生成自包含 HTML，使用带行标题和列标题的表格，按指定画幅设置容器并将来源写入页脚。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/render_card.py --html comparison.html --offline --width 1600 --height 900 --out comparison.png
```

交付 HTML 及所需预览图。逐行对照原表，检查列序、正负号、币种和限定词，逆向抽查一条容易混淆的记录。在无脚本环境核对固定画幅内全部内容。
