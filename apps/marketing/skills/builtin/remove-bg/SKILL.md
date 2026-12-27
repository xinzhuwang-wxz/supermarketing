---
name: remove-bg
description: 用于给商品图、人像或其他静态图片抠除背景，输出透明 PNG、纯色底图或换景成品。根据原图和目标背景选择已获许可的本地模型，检查透明通道、孔洞、发丝和色边。缺少模型时说明待补项，视频绿幕处理用 green-screen。
layer: produce
---

# 主体抠图与换底

确认主体和需要保留的孔洞、阴影。用 remove_bg.py check 核对依赖，另行确认所选权重已在本地且有使用权。缺模型时先报告，不主动下载。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/remove_bg.py remove --input source.png --model u2net --output cutout.png
```

检查 alpha 通道和深浅两种底色上的边缘。替换背景按需加 --bg-image 或 --bg-color，核对尺寸、遮挡与色边。
