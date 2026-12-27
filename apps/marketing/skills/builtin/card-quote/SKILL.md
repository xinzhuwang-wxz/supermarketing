---
name: card-quote
description: 用于把一句引语或一组关键数字做成横版分享图。依据原句、署名或数据出处设计本地 HTML，保留单位、统计时期和分母，离线渲染为默认 16∶9 的 PNG。交付前逐字核对实图，检查来源和文字是否被裁切。
layer: produce
---

# 横版引语卡

按已确认的原句设计新的自包含 HTML，固定单个画面，文字转义后排版。引语保留作者与来源，数字保留时期、单位、分母及口径。默认 1600×900，用户指定尺寸时同时改页面与视口。使用本机字体和已授权的本地图片。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/render_card.py --html quote.html --width 1600 --height 900 --offline --out quote.png
```

打开实际 PNG，逐字比较来源、符号和署名，确认无滚动条、裁切或遮挡。只交付 HTML 不能算已出图。
