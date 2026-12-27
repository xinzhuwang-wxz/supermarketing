---
name: skill-douyin-upload
description: 为抖音图文或短视频准备本地发布预演与人工交接。用于提交前核对标题、正文和本地图片或视频。按素材类型生成待审报告与交接单，列出缺件并保留原素材，由用户在创作者平台核对账号并提交，凭作品链接和平台状态回填结果。
layer: publish
---

# 抖音人工交接

确认要交付的标题、正文和本地素材。图文运行 `python skills/shared/scripts/douyin_publish.py publish --title "标题" --content "正文" --images "图一.png,图二.png" --rehearsal-report --handoff`。视频改用 `publish-video` 和 `--video`。虚构演练附加 `--fictional`。

交付 review 指向的待审文件和原素材。缺少素材时列出缺件，保留本地文字稿。由用户在创作者平台核对账号并提交，以原作品链接和平台状态回填，预演不能记为已发布。
