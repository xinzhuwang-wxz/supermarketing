---
name: video-intro-outro
description: 用于为现成视频添加片头、片尾或固定说明卡。核对标题、品牌素材授权、停留时长和目标画幅，统一视频规格后再拼接。交付包含原正片的新文件，检查接缝、声音连续性、末帧与总时长。
layer: produce
---

# 片头片尾拼接

用 intro_outro.py card --title "确认后的标题" --duration 3 --output intro.mp4 制作标题片或采用用户素材。核对标志、时长和画幅。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/intro_outro.py attach --main main.mp4 --intro intro.mp4 --outro outro.mp4 --output final.mp4
```

仅需片头或片尾时省略另一参数。核对实际时长、标题和拼接处音量，确认主片首尾句完整。
