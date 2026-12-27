---
name: beat-sync-video
description: 用于把照片或视频片段剪成随音乐节拍换镜的短片。输入已获授权的音轨和按顺序排列的素材，检测节拍后按指定间隔切换画面，核对起拍、密集段与片尾收束。固定每张照片展示时长时用 slideshow-video。
layer: produce
---

# 节拍剪辑

用 beatsync.py beats --music track.wav --save-list beats.json 先查看节拍。确认输入顺序与重复播放范围。--every 控制隔几个节拍换镜。无法确定节拍时说明是否改用固定间隔。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/beatsync.py build --input first.png second.mp4 --music track.wav --every 2 --effect none --output montage.mp4
```

检查起拍、节拍密集段和片尾。实听音轨，核对转场是否遮住关键信息，记录确实采用的时间间隔。
