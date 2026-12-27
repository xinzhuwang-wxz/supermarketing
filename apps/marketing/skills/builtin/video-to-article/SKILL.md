---
name: video-to-article
description: 用于把访谈、演讲或教学视频改编成图文稿。依据带时间码的原文组织段落，选取有权使用的真实视频帧并安排图位，核对引语和步骤顺序。交付正文、图注、来源时间点及待编辑确认的疑问。
layer: produce
---

# 视频转图文

转录含 duration_sec 及逐条 index、start、end、text。方案的 videoSha256 和 transcriptSha256 必须取自实际文件。提供 title，各 sections 填 heading、body 和引用转录编号的 cues。frames 至少一项，用 at 秒数和 label 标明画面。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/builtin/video-to-article/scripts/export_article.py --video source.mp4 --transcript transcript.json --plan article-plan.json --output outputs/article-package
```

交付 article.md 与 assets 内的 transcript.txt、transcript.json 和实图。对照画面和引用时段，确认没有脱离原意。
