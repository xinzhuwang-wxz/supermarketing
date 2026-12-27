---
name: skill-bilibili-upload
description: >-
  B站视频投稿：把视频投稿到哔哩哔哩，支持标题/简介/分区/标签/封面/转载声明/定时发布。
  当用户说"投稿B站""发B站""上传到哔哩哔哩""B站视频发布""投个稿""发到bilibili"时使用。
  仅准备 B站本地审阅稿、视频或人工交接时也可使用本地分支。
  复用 biliup 的 stream_gears SDK，扫码登录 + cookie 复用。
layer: publish
---

# B站视频投稿（bilibili-upload）

仅做本地交接时，创建独立项目，给可播放下载的原视频副本和可下载说明。标题简介逐字保留，分区、标签、封面未提供即标待确认。用户给的是虚构演练时在每份说明中明确写「虚构演练，仅供内部验收」。只记录已核对的素材属性，未核验的账号和平台规则不写结论，不启动登录、远程草稿、投稿或排期。

本地说明使用 `skill-cross-platform-publish/scripts/publish_dispatch.py prepare --manifest -`，`platforms` 为 `['bilibili']`，`content` 传原题、简介、用户确认的标签、`simulation` 与 `pending` 待确认字段名。按返回路径交付说明，把已提供的原视频复制到同一新项目中。不要再用上传前的规则表改写交接说明。

传入的 `content.body` 只放用户明确指定为简介的原文，不拼接状态、文件尺寸、原片路径、素材说明或交接指令。虚构状态由 `simulation` 生成，未填写项由 `pending` 表达；附带素材参数如果用户需要，在对话里另说，不能进入可复制简介。

> 复用已锁定 **biliup / stream_gears** SDK 做 B站投稿。走 `scripts/bili_upload.py`（分区名映射 + 参数校验 +
> dry-run 预览 + 执行）。

## ⚠️ 环境依赖

| 依赖 | 说明 |
|------|------|
| biliup / stream_gears | 使用项目 Python 虚拟环境安装锁定依赖；PyPI 包不是 `biliup` CLI |
| TV 登录配置 | 部署方提供已授权的 BILIBILI_APP_KEY 与 BILIBILI_APP_SECRET，缺少配置时只做本地交接。 |
| B站 cookie | 首次需 `login` 扫码登录生成（默认 `cookies.json`），之后复用 |
| 外网 | 登录与投稿需访问 B站 |

无头/无网环境可做 `check` 与 `upload`（省略 `--exec` 即 dry-run 预览命令），真实投稿需上述条件。

入口保持当前 Python 解释器，经项目内 `bili_upload_runtime.py` 调 SDK，不依赖 PATH 中的其他 biliup 安装。扫码登录复用 `bili_login.py`，实际投稿后仍须平台读回核验才记录成功。

## 输入

| 字段 | 必填 | 说明 |
|------|------|------|
| 视频 | 是 | 要投稿的视频文件 |
| 标题 | 推荐 | 默认取文件名 |
| 分区 | 推荐 | 分区名（知识/科技/生活…）或 `--tid` 数字 |
| 标签/简介/封面 | 可选 | 标签逗号分隔；封面图；简介 |

## 执行

脚本路径（相对项目根）：`skills/builtin/skill-bilibili-upload/scripts/bili_upload.py`（各子命令 `-h`）。

```bash
# 0) 检查环境
python <skill>/scripts/bili_upload.py check
# 1) 首次登录（扫码，生成 cookies.json）
python <skill>/scripts/bili_upload.py login --cookie cookies.json
# 2) 看分区
python <skill>/scripts/bili_upload.py tid
# 3) 预览投稿命令（dry-run）
python <skill>/scripts/bili_upload.py upload --video out.mp4 --title "标题" \
  --partition 知识 --tag "AI,教程,效率" --desc "简介" --cover cover.jpg
# 4) 真正投稿
python <skill>/scripts/bili_upload.py upload --video out.mp4 --title "标题" \
  --partition 知识 --tag "AI,教程" --cover cover.jpg --cookie cookies.json --exec
```

- 转载：`--copyright 2 --source <原链接>`。
- 定时发布：`--dtime <10位时间戳>`（距今需 >4 小时）。
- 分区可用中文名（内置 30 个常用）或 `--tid` 数字。
- 投稿成功后自动**读回对账**（直连 member 稿件接口：标题前缀 + 时间窗找新稿件，四档结论）；读回未核实会明确报出并提示人工核对，不会把未核实当成功。

## Profile 感知

- 有 Profile：默认分区/标签贴合 `platforms.md` 的 B站定位与 `style.md` 垂类；标题风格对齐人设。
- 无 Profile：询问分区，标签按内容主题给。

## 规则

1. 投稿前先 `check` 确认 biliup 与 cookie；未登录先 `login`。
2. 先省略 `--exec` 预览命令与参数（默认即 dry-run），确认后再加 `--exec` 投稿。
3. 脚本会在 dry-run 提醒风险、真发前强制扫描标题/简介/标签/转载来源，发现密钥、内部地址或路径时阻止投稿。
4. 投稿成功后自动读回对账（读回对上才算成功），再调用 `skill-publish-log` 记录平台、时间、标题与内容标识；失败不得记为成功。
5. B站以横版 16:9 为主；竖版素材可先用 video-reframe 处理。
6. 分区选错会影响推荐，拿不准让用户确认分区。
7. 封面、标签（≤10）显著影响点击与推荐，尽量补全。
8. cookie 属敏感信息，妥善保存，不外泄。

## 参考来源

包装 biliup（biliup/biliup-rs，成熟的 B站命令行投稿工具，Rust 后端），支持完整投稿参数
（分区 tid、标签、封面、转载、定时）。本 SKILL 加中文分区映射、参数校验与 dry-run 预览。

<!-- Modified by SuperMarketing for public distribution. See `skills/shared/NOTICE.md` -->
