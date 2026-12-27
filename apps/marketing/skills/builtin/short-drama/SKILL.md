---
name: short-drama
description: 用于把已确认的故事做成分集短剧。按角色、场景和镜头整理台词与画面参考，核对配音和素材的使用权。保留每次生成的结果与费用，按镜头检查连续性，交付分集脚本、镜头清单和实际完成的成片。
layer: produce
---

# 短剧分集制作

用 drama_ops.py scaffold --series 剧名 建立剧集。通过 ref add、ref review 登记并目视核对获准的角色与场景参考。逐集记录台词、镜号、角色引用、时长和原素材。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/builtin/short-drama/scripts/drama_ops.py shots validate --series 剧名 --episode 1
```

用 scripts/dubbing.py plan 检查每镜能否容纳台词。远程生成先核对授权与预算，保留 operation-id，结果不明时查原回执。用 storyboard 整理已验证素材，再交 auto-short-video 合成。复查声音、动作和道具连续性，缺镜单列。
