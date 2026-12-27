---
name: clipify
description: 用于把访谈、演讲或长口播按完整语义剪成独立竖版短片。从时间码或转录中挑选问答与转折，保留上下文，用固定画幅和模糊衬底适配竖屏，可烧录已校时的字幕。逐段检查出框和字幕时点，不含自动跟脸或逐词对齐。
layer: produce
---

# 口播短片剪辑

根据用户提供的时间码或本地转录定位完整问答。先看每个边界前后几秒，保留必要的条件和转折。segments.json 写入 segments 数组，逐项指定 start 与 end 秒数和 label。默认用模糊衬底适配比例，保留人物原画。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/highlight_cut.py cut --input source.mp4 --segments segments.json --reframe 9:16 --reframe-mode blur --output clips
```

在成片时间轴上另行校准字幕并使用 subtitle_ops.py burn --input clip.mp4 --sub clip.srt --output subtitled.mp4。逐条核对人脸是否出框、语义是否完整和实际字幕时点。该流程无自动跟脸或逐词对齐，若指定这些效果，列明未完成项。
