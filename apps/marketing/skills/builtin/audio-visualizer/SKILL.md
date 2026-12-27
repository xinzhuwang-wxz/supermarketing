---
name: audio-visualizer
description: 用于将播客、录音或已获授权的音乐制作成带原声的动态波形、频谱或柱状图视频。根据音频、画幅、颜色及可选的标题和封面渲染，检查静音段、峰值和结尾的音画同步。按节拍切换照片时用 beat-sync-video。
layer: produce
---

# 音频可视化

先核实音轨时长、声道与使用权。按需要选择 waves、bars、spectrum 或 cqt，尺寸采用宽x高。封面和标题仅使用用户确认过的内容。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/audio_viz.py render --input input.wav --mode waves --size 1080x1920 --output waveform.mp4
```

对照原音试听开头、静音段、峰值与结尾。以导出文件的视频轨和音频轨为准，缺音或不同步时重新对齐。
