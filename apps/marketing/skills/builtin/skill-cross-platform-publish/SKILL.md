---
name: skill-cross-platform-publish
description: >-
  跨平台分发与交接：一份内容按渠道准备并交接（小红书/抖音/B站/公众号/快手/视频号/知乎/今日头条）。
  按各平台格式约束（字数/比例/标签/内容类型）适配内容，再逐个委派对应平台发布 SKILL。
  当用户说"一键发布""同时发到多个平台""多平台发布""一稿多发""全平台发""发到抖音+小红书+B站"
  "分发到各平台"时使用。适配由 LLM 做，路由与约束检查由 scripts/publish_dispatch.py。
  用户要求多个平台分别准备人工发布包或待审交接稿，也使用本技能的本地准备流程。
layer: publish
---

# 跨平台分发与交接

> 一稿多发：按各平台规范适配同一份内容，再逐平台委派发布 SKILL。走
> `scripts/publish_dispatch.py`（约束检查 + 平台→publisher 路由 + 派发计划）。
> **内容适配由你（LLM）完成，实际发布委派各平台 publisher SKILL。**

## 支持平台 → 发布 SKILL

| 平台 | publisher SKILL |
|------|-----------------|
| xiaohongshu | skill-xhs-publisher ✅ |
| douyin | skill-douyin-upload（仅人工交付） |
| wechat（公众号）| skill-wechat-publisher（公众号交接与授权存稿） |
| bilibili | skill-bilibili-upload ✅ |
| kuaishou | skill-kuaishou-upload ✅ |
| weixin-channels（视频号）| skill-channels-upload ✅ |
| zhihu | skill-zhihu-publisher ✅ |
| toutiao（今日头条）| skill-toutiao-publisher ✅ |

`python <skill>/scripts/publish_dispatch.py platforms` 看全部平台及约束。

## 输入

内容清单 manifest（JSON）：
```json
{
  "content": {"title": "...", "body": "...", "tags": ["...", "..."], "media_type": "video"},
  "platforms": ["xiaohongshu", "douyin", "bilibili"]
}
```

## 执行流程

### 只准备本地交接

用户要求人工发布材料、只保存或只预览时，按平台分别交付可下载稿件，标「待审核／未提交平台」。可用 `plan` 检查已有约束，但计划条目不是实际发布。用户指定原稿逐字保留时，不重写标题和正文，不补地点、店铺、日期、价格、图片或承诺。某个平台需要额外材料时，单列当前缺项，不声称素材已提供或通用建议为强制前置。完成后只返回本地产物，不调用平台发布、账号连接、发送通知、排期、短链或回填已发布。

未提供的标题和标签写在内部待补项，不替用户填写。没有核验的篇幅、配图比例和审核规则不能标成必需。为本次交接创建新的输出文件或版本，保留同项目旧稿；只有用户明确要求覆盖指定文件时才替换它。交付前核对实际保存内容与这些条件一致。

只交接原稿且不发布时，直接用 `scripts/publish_dispatch.py prepare --manifest -`，从标准输入传入上述 JSON；只填用户实际给出的稿件字段。用户说明虚构或演练时，将 `content.simulation` 设为 `true`，让每份独立文件保留标识。此命令会为每个平台生成新目录下的待审稿，保留原文，不附平台要求或任何外部动作。用返回的文件链接交付，不再另写同名文档，不使用实际发布的 `plan`。

脚本路径：`skills/builtin/skill-cross-platform-publish/scripts/publish_dispatch.py`。

```bash
# 1) 生成派发计划（校验各平台越限 + 路由到 publisher）
python skills/builtin/skill-cross-platform-publish/scripts/publish_dispatch.py plan --manifest content.json
```
2. **按计划为每个平台适配内容**（你来做）：
   - 依 `constraints_note` 与 `warnings` 精简标题/正文、删减标签、调整话题格式。
   - 依 `recommend_aspect` 决定是否用 **video-reframe** 转比例（如竖版转横版发 B站）。
   - 语气/话题按平台生态本地化（小红书亲和+emoji、B站梗、知乎专业、抖音短平快）。
3. 核对账号、版本和平台动作。仅在用户逐项授权后到发布中心操作。抖音使用人工交接，公众号存稿和发表分别确认。
4. 按原操作编号查回结果，分开记录本地文件、平台草稿、提交和正式发表。状态未知时禁止重复执行。
5. 默认不发通知。若用户仅要通知文案，调用 skill-publish-notify 的 preview。通知实发需独立授权。

## Profile 感知

- 有 Profile：默认目标平台取 `platforms.md` 已开通的账号；各平台语气/话题贴合 `style.md`；
  合规底线遵守 `preferences.md`。
- 无 Profile：询问目标平台，用平台通用规范适配。

## 规则

1. **不要一稿原样多发**——每个平台按其约束与生态适配（这是本 SKILL 的核心价值）。
2. 发布前用 `plan` 检查越限，逐条消除 warnings 再发。
3. 视频跨横竖平台先用 video-reframe 转比例，别直接发导致黑边/裁切。
4. 每个平台的实际发布委派其 publisher SKILL；未部署 publisher 的平台先提示用户。
5. 排期须单独确认平台、账号、时区与时间。

## 参考来源

一稿多发的关键不是"复制粘贴"而是"按平台重适配"。本 SKILL 用约束注册表把各平台的字数/比例/
标签/类型规则固化，路由到对应 publisher，适配交给 LLM，发布交给平台 SKILL。

<!-- Modified by SuperMarketing for public distribution. See `skills/shared/NOTICE.md` -->
