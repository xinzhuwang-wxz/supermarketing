---
name: xhs-note-creator
description: 当用户说“写小红书笔记”“小红书图文”“种草文案”“出一套卡片”或“小红书视频”时使用。核对素材、卖点和原文，写标题、正文、配文和话题，按任务交付短视频分镜或整套图文。整套图文默认 3–9 张，逐张验收实图与元数据。单独渲染用 card-xiaohongshu，跨平台文案用 social-content。
layer: produce
---

# 小红书笔记创作

用户指定本地稿件的卡片数量、画幅及确切文案时，以这些为准；内部两张预览可以交两张，不必套默认 3–9 张。逐字稿不改写、不补标题备选或标签，直接核对卡面文字及下载文件。只用提供的素材，不加卖点、保证或擅自生图。若交付要求包括可下载配文，除图之外必须保存逐字的配文文件，并实际给出该文件和每张图片的可打开链接；聊天里复述配文不等于交付文件。只做本地时不连接账号或发布。

用户只要求标题、正文、标签或审稿稿件时，按文字稿交付，不自动生成卡片、图片、视频或长文；执行素材事实核对、写作、证据核对和落盘。下列视觉、分镜、长文和 `meta.json` 门禁仅在对应产物被要求时执行。

### 已有稿件的局部编辑

先读取用户指定的当前稿件，保存编辑前内部副本，确定唯一目标文件、允许变更的文字和另存要求。仅修改用户明确指定的部分；标题备选、状态、待决事项、正文、格式和其他内容即使看似需要同步，也不自动调整。已有不一致可以在交付说明中提出，不改写未授权部分。另存时从原文件复制并只修改指定范围，保留原文件。

明确的文字替换使用 `python3 skills/builtin/copywriting/scripts/check_scoped_edit.py <编辑前副本> <实际交付文件> <替换清单.json>`：清单为按顺序执行的对象数组，每项 `old`、`new` 为精确原文及新文，`count` 为预期出现次数（默认 1）；包含足够上下文定位目标，匹配数量不符或多出改动则停止交付并修正。对于用户授权范围内的非逐字改写，先保存前后差异，逐项对照用户授权检查，范围外任何变化恢复原文；不以整篇重写替代局部修改。检查器只能证明与清单一致，还须核对清单确实符合用户请求。保存后读回同一文件或另存文件并核对，交付可下载的实际文件。

仅要求另存且改动可表达为精确替换时，优先用 `python3 skills/builtin/copywriting/scripts/create_scoped_edit.py <原文件> <新文件> <替换清单.json>` 直接生成新文件；清单每项只含 `old` 和 `new`，`old` 须在当前文本中唯一，必要时带上定位上下文。工具拒绝覆盖已有目标或处理不唯一的匹配，保留原文件和其他字节。生成后仍运行上面的范围检查并读回；不以模型重写整篇文件。用户要求更新原文件时，先生成独立候选并对原稿核验差异，再确认原稿自读取后没有变化，才更新指定文件并读回；若有并发变化则停止覆盖并重新核对。

## 产品事实与证据门

从当前请求和附件整理已确认事实、未知事项与用户授权的行动；未提及或明确未知的信息不能成为事实。配料、功能和选项的列举不表示完整清单，不推导排他、感官、功效、适用人群、生产来源、销售状态或日期。邀请评论不等于承诺回复、采用意见或后续操作；品牌做出的任何承诺须经用户授权。品牌稿默认品牌视角，未提供并授权真实体验时不写亲测、顾客经历或反馈。素材不足时保留已知事实和互动，缺少证据的卖点或栏目直接省略，不为标题、情绪、转化或格式补造。

全部可交付文字（标题和备选、正文、配文、标签、评论引导、卡片或分镜）在交付前按 `../copywriting/SKILL.md` 的“证据核对操作”建立完整证据表并运行其检查器；用于核对的草稿须覆盖所有可交付文字，所引用的来源仅限本次用户要求和附件等已确认材料。对每个事实或承诺，检查原文是否支持完整含义；对创意段检查是否暗含事实、受众、因果、时间或承诺。检查器只验证覆盖和引文存在，不判断语义。不能证实的内容删除或独立列为待确认；修改后重跑检查，读回实际交付文件和其他文字载体再核对，避免自检与成稿矛盾。内部证据表不作为发布内容。

证据检查通过后，先暂停交付，按完整句子和标签做一次读者视角反向审阅：分别写出读者可能理解的产品状态和时间、品牌后续行动、读者参与及决策权限，再对照资料标为已确认或未知；表达既可能指介绍也可能指已发生的事件时，按可能造成的较强事实理解检查。用户授权收集偏好只允许询问偏好，不意味着读者决定产品或品牌必须采纳。对未知的隐含结论，改成中性的介绍、开放问题或明确标注的待确认信息；无须删去自然语气、节奏和创意。对标题备选和评论话术也执行相同审阅。修改后重建证据表并读回最终文件，不把检查器通过当成语义审核通过。

把一个主题 + 可选素材，生成**图文卡片组**或**短视频分镜脚本**，按规范输出到 `outputs/`。

## 核心理念

小红书读者看的不是长文，是**卡片组**或**短视频**。长文原稿只是中间产物。

- **图文帖**：3-9 张 3:4 竖版卡片（cover + content × N + ending），每张 ≤80 字
- **视频帖**：15-90 秒竖屏视频分镜 + 封面卡

### 爆款 5 大原则

1. **真实素材优先**：截图、对比图 > 纯 AI 生图
2. **聚焦核心卖点**：用公式判断优先级（稀缺性 × 实用性 × 可感知）
3. **高级感视觉（走 card-design，别做糙卡）**：卡片视觉**统一走 [card-design](../card-design/SKILL.md) 设计系统**（选风格锁 spec、字大字细、填满画幅、禁大 emoji 廉价感）。文案要口语化、真实感，但**视觉不能糙**——想要「素人 / 手账」质感就选 card-design 的**手账贴纸 / 奶油温柔**风格（仍是高质量 HTML 渲染，不是糙 t2i 大 emoji）。
4. **信息清楚**：优先解释有证据的用途；未确认的痛点或收益不写成产品效果
5. **快速迭代**：V1(60 分) → 用户反馈 → V2(70 分)

详细方法论：`references/xiaohongshu-viral-methodology.md`

## 工作流

按用户请求选择文字、图文或视频路径，并执行相应步骤；事实和证据门对所有路径适用。

### Step 0 — Intake

1. **主题 / 目标读者 / 核心观点**
2. **输出形态**：图文 or 视频？（默认图文）
3. **素材**：有无现成文字/图片/视频？
4. **风格**：视觉风格走 **card-design 风格库**（9 种：瑞士极简/杂志编辑/新中式墨韵/奶油温柔/多巴胺 Y2K/高奢黑金/手账贴纸/极客终端/植物清新）——在 Step 5A 出卡时由 card-xiaohongshu 引导选定，这里先不锁死。
5. **卡片数量 / 视频时长**：图文默认 5-7 张；视频默认 30-60 秒

### Step 0.5 — 卖点/亮点分析（推广/分享/测评类按需）

1. 列出所有功能/特性/亮点
2. 让用户对每个点打分：
   - 稀缺性（1-5）：别人有吗？
   - 实用性（1-5）：解决多大问题？
   - 可感知（1-5）：用户能直接看到吗？
3. 得分 = 稀缺性 × 实用性 × 可感知
4. 选 Top 1-2 作为核心卖点

### Step 1 — 素材清点（有素材才做）

如果用户提供了素材，先用脚本生成清单：

```bash
python3 skills/builtin/xhs-note-creator/scripts/analyze_material.py <path>... \
  --out <work-dir>/reference/materials.json \
  --frames-dir <work-dir>/reference/frames
```

素材价值排序：对比图 > 功能演示 > 数据图表 > 品牌素材

### Step 2 — 采集外部参考（观点类/资讯类必做）

按 `references/reference-search.md` 执行，核心数据 ≥2 个来源交叉验证。

### Step 3 — 写原稿

按用户要求的篇幅和格式写作；未要求长文时无需先写长文。只在继续制作需要用户决定或授权时等待确认。

### Step 4 — 去 AI 化

用户要求逐字保留的文字直接核对原文，需创作或改写的文字走以下流程。

去 AI 感规则统一走 text-polisher 权威源，不在本 SKILL 维护副本：

- 中文规则（含小红书素人感/闺蜜语气/emoji 节奏特化）→ `../text-polisher/references/zh-ai-markers.md`
- 通用填充短语 → `../text-polisher/references/phrases-to-remove.md`
- 公式化结构 → `../text-polisher/references/structures-to-avoid.md`

按其五层原则完整扫描重写，质量评分满分 50。

### Step 5 — 分发：图文 or 视频

#### 5A. 图文帖：拆成 3-9 张卡片

- cover（第 1 张）+ content（中间）+ ending（最后 1 张）
- 每张 ≤80 字
- 一张卡只讲一个论点
- 全套配色/字体/风格保持一致（由 card-design 选中的那一套贯穿整组）

**卡片视觉一律走 card-design 高质量管线，别用糙 t2i / 大 emoji 素人卡。** 按有无真实照片分两条渲染路径（策略写入 `meta.json`，枚举与 `references/meta-schema.md` 一致）：

| 策略 | 适用 | 渲染路径 |
|------|------|----------|
| `html_card` | 纯文字卡 / 概念卡 / 数据卡（**默认、最常用**） | **走 [card-xiaohongshu](../card-xiaohongshu/SKILL.md)**：读 [card-design](../card-design/SKILL.md) 选风格锁 spec → 写 HTML → `render_card.py` 出图 → `card_audit.py` 硬门禁 |
| `text_on_photo` | 有真实照片 + 钩子文字（真实素材最佳） | Pillow `scripts/text_on_image.py`（小红书真实素材路径，保留） |
| `collage` | 有 2-4 张互补照片 | Pillow `scripts/collage_3x4.py` |

> 纯文字/概念/数据卡**不再走用户自备 t2i**——统一由 card-xiaohongshu 渲染，保证视觉质量；只有「真实照片卡」才走 Pillow 路径。

#### 5B. 视频帖：写分镜脚本

- 6-12 个分镜，每镜 2-8 秒
- 每镜含：narration（≤30 字）、on_screen_text（≤15 字）、visual、material_ref
- 出一张 cover 卡作为封面

### Step 6 — caption + hashtags + 标题

**标题**：从公共源 `skills/shared/references/hook-title-formulas.md` 选标题公式（痛点+方案 / 提问式 / 发现式 / 热点词 / 身份共鸣等），产 2-3 个备选。

**caption**：按用户要求确定长度和语气，以已确认信息和授权 CTA 组织；emoji 按需使用。

**hashtags**：选与已确认主题相关的标签；不通过标签暗示未经确认的功效、人群、地点或场景。

### Step 7 — 落盘

```
outputs/主题名/{YYYY-MM-DD}/{短标题}_{时间戳}/
├── {完整标题}.md        # 长文原稿
├── meta.json            # 元数据（卡片/分镜/caption/hashtags）
├── images/              # 最终卡图 / 封面
└── reference/           # materials.json / 搜索结果
```

目录名走脚本标准化：`python3 skills/builtin/xhs-note-creator/scripts/normalize_slug.py "标题" --with-ts`

### Step 8 — 校验

所有产物先经过上述产品事实与证据门。文字稿核对落盘正文及备选；图文或视频产物还需按适用格式执行以下门禁。

**① 文本/结构门**（标题/caption/hashtag/卡片字数与结构）：

```bash
python3 skills/builtin/xhs-note-creator/scripts/validate_meta.py outputs/主题名/meta.json
```

明确要求内部图文稿、两张卡、短配文或不加标签时，对本地图文稿运行同一命令并加 `--local-image-draft`；另将卡图数、尺寸、逐字文案、下载配文与用户输入逐项对照。

**② 视觉门**（仅 `html_card` 路径，渲染后跑；死空白/密度硬门禁）：

```bash
python skills/builtin/card-design/scripts/card_audit.py audit -f "outputs/主题名/card_*.png"
```

任一非 0 退出 → 修改后重跑，直到通过。不交付未校验的产物。

## 不要做的事

- 不写 H1；标题只放 `meta.json.title`
- 不在正文末尾写参考来源
- 不在 `.md` 里留 `【插入图片】` 占位符
- 创作或改写不跳过 Step 4（去 AI 化）；交付不跳过 Step 8（validate）
- 不手算目录名，一律走 `normalize_slug.py`

## Profile 感知

- **有 Profile**：读取赛道、目标受众、内容风格，对齐笔记语气和标签策略
- **无 Profile**：询问基本信息后以通用种草风格输出

## 工具依赖

- Python 3.8+、Pillow（必需，真实照片卡路径）
- playwright + chromium（`html_card` 路径渲染卡片，走 card-xiaohongshu；首次 `pip install playwright && playwright install chromium`）

## 参考资料

- **卡片视觉** → [card-design](../card-design/SKILL.md)（设计系统/风格库，出图前必读）+ [card-xiaohongshu](../card-xiaohongshu/SKILL.md)（HTML→截图渲染管线）
- `references/xiaohongshu-viral-methodology.md` — 文案/卖点/标题/情绪方法论（视觉部分已交 card-design）
- 去 AI 化 → `../text-polisher/references/zh-ai-markers.md`（权威源，含小红书特化）
- 钩子/标题公式 → `skills/shared/references/hook-title-formulas.md`（公共源）
- `references/material-intake.md` — 素材处理流程
- `references/image-sourcing.md` — 图片来源处理
- `references/meta-schema.md` — 元数据字段定义
- `references/output-spec.md` — 输出目录规范

## 成品核验

交付整套图文卡片时，提供所有实图与 meta.json。逐张比对元数据、定稿文字、素材来源和顺序。文字改稿与分镜策划独立验收。

独立审校须逐张阅读卡片与配文，确认样本范围、事实依据和图片授权。未通过时替换错误图文并重跑元数据与卡片检查，再逐张审阅。
