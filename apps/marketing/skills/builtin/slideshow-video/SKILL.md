---
name: slideshow-video
description: 用于将一组已授权照片制作成带文字说明的幻灯片视频。确认图片顺序、停留时长、转场和画幅，逐页核对裁切与字幕安全区。交付可播放的视频和按原始照片排列的镜头表，保留素材与成片的对应关系。
layer: produce
---

# 照片幻灯片视频

按序列出实际文件，--per 指定每张停留秒数。--captions-file 每张一行。含文字或人脸时优先使用 pad，只有允许时才裁边或加获准配乐。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/slideshow.py build --input first.jpg second.jpg --per 4 --fit pad --transition fade --output slideshow.mp4
```

核对首尾、照片与字幕对应、转场重叠与实际时长。缺图保留在清单并说明。
