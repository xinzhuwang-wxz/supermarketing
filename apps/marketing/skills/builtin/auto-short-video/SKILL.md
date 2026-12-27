---
name: auto-short-video
description: 用于把已有图片和视频片段按分镜合成短视频。按镜头顺序和停留时长安排素材，叠加指定旁白、字幕和获准配乐，导出整条成片。逐镜核对裁切、口播和字幕时点，缺少素材时列出待补镜头。
layer: produce
---

# 分镜合成短视频

编写 storyboard.json，size 为宽x高，shots 按顺序排列。每镜用 image 或 video，图片须给 duration 秒数，可加 caption。原图不能裁切时选 motion 为 static。全片旁白用 narration，单独字幕用 subtitle，只有授权音乐才填 bgm。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/builtin/auto-short-video/scripts/assemble.py assemble --storyboard storyboard.json --output outputs/星空观察/final.mp4 --resume
```

检查逐镜顺序、旁白总长、字幕时码、画幅及结尾。缺少素材先列出缺口。中断后只在素材与版本一致时使用 --resume，重新导出另选文件名。

相对素材路径从分镜文件所在目录解析。通过标准输入传入时，以当前目录为准。outputs/ 开头的路径使用项目内容库。系统须有 ffprobe、能编码 H.264 和 AAC 的 FFmpeg，烧录字幕还需 libass。运行 selftest 子命令会用临时色块检查编码、合成和回读，完成后删除测试文件。

视频镜头需要原声时设 audio_mode 为 native，换配音时设为 dub。短剧通常选 pad_mode 为 trim，短片段末尾定格。全局 sfx 中每条音效填写 file、全片起始秒数 at 及相对音量 volume。上一版已启用检查点时，可用 --checkpoint-from outputs/星空观察/final.mp4 在同一项目内另存新版。
