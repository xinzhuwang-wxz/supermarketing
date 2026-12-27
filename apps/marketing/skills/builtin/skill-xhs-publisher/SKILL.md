---
name: skill-xhs-publisher
description: 准备小红书图文或视频的发布交接稿。用于根据标题、正文和素材顺序进行本地预演，返回待审文件并说明提交状态。仅需草稿时不打开浏览器，账号登录与实际发布分别确认授权，结果未知先查原任务。
layer: publish
---

# 小红书交付

默认在本地预演。运行 `python skills/shared/scripts/xhs_publish.py publish --title "标题" --content "正文" --images "图一.png,图二.png" --rehearsal-report --handoff`。视频使用 `publish-video` 与 `--video`。虚构演练另传 `--fictional`。返回 review 对应的文件，并明确尚未提交。

用户只要草稿时不启动浏览器。用户明确授权账号操作后，通过发布中心核对平台、账号、版本、素材顺序与目标动作。授权登录和授权发布分开确认。结果不明时按原任务查回，禁止重发。
