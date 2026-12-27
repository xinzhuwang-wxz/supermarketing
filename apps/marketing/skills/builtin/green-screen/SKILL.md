---
name: green-screen
description: 用于给绿幕或其他纯色背景的视频抠像换景。根据前景视频、幕布颜色和获准的背景素材调整颜色相似度及边缘混合，合成新视频。抽查头发、手部运动和衣物是否被误抠除，复核声音同步。静态图片抠图用 remove-bg。
layer: produce
---

# 绿幕合成

取样光照最差、轮廓移动最快和头发细节最多的画面。先选取接近幕布的颜色，再分别调整 --similarity 与 --blend。背景图、纯色和模糊处理按要求选择其一。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/chromakey.py key --input foreground.mp4 --bg backdrop.png --output composite.mp4
```

逐帧检查细边、溢色、运动遮挡和手指缝隙，复核背景许可及声音同步。颜色接近衣物时先做短段复查。
