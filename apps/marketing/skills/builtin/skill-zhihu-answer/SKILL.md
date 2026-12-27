---
name: skill-zhihu-answer
description: >-
  知乎问答回答发布：在知乎问题下发布原创回答——搜热门问题、检查可答性、写内容、
  Playwright 发布（编辑器内容核对 + 单次原生提交）。当用户说"回答知乎问题""在知乎问答下回答"
  "发知乎回答""知乎答题""帮我回答这个知乎问题""批量回答知乎"时使用。与 skill-zhihu-publisher
  区别：那个发**专栏文章**（zhuanlan），本 SKILL 专发**问答区的回答**；回答内容写作用制作层 SKILL
  （novel-writer / copywriting）。
  用户给出知乎问题并只要本地回答草稿时，也使用本技能的只读准备分支。
layer: publish
---

# skill-zhihu-answer（发布层 · 知乎问答回答）

仅本地起草、已有问题和素材时，不搜题、不看账号或编辑器、不建立平台草稿。文件单列问题原文、可核验事实与待审回答；说明虚构样本和未提交状态。创作沿用用户给的事实，未知口感、优劣、菜单、供应计划或点单不作断言，可用中性问题保留选项。交付前核对保存正文，不把写作设想混在事实表里。

用户要求对本地回答进行不联网的发布预演时，只用
`skills/shared/scripts/zhihu_answer.py --question-text <用户提供的问题文字> --content-file <本地回答的真实路径>`。
已有逐字正文时，使用 `--answer-text <原句>` 代替 `--content-file`，一次执行，不加标题、前缀或行尾。
用户说明虚构时加 `--fictional`。只呈现返回的 `review` 和（如有）`answer` 文件，
读报告核对正文字符数，答复只说明本地预演完成，问题可答性、平台编辑器和审核均未核验。
命中疑似敏感信息只交检查报告，请用户先检查原稿。未授权访问知乎时，不使用需要打开问题 URL 的预检步骤。

虚构或用户转述的问题没有真实邀请证据，直接作答，不写「谢邀」。从「筹备中」不能推出营业状态、店铺地点、门店规模或自称社区小店。只用已确认称呼和状态，不通过预设身份增加信息。

> 在知乎问答帖子下发布原创回答：搜索热门问题 → 检查可答性 → 调用制作层 SKILL 写内容 → Playwright 发布。
> 核心脚本：`skills/shared/scripts/zhihu_answer.py`（CWD=项目根）。命令速查见 `references/commands.md`。

---

## 与其他 SKILL 的区别

| SKILL | 定位 |
|---|---|
| **skill-zhihu-answer（本 SKILL）** | 知乎问答帖的**回答发布**：搜题 + 写内容 + 发布 |
| skill-zhihu-publisher | 知乎**专栏文章**（zhuanlan）发布，非问答回答 |
| skill-cross-platform-publish | 一稿多发，多平台分发 |
| novel-writer / copywriting | 制作层，生产回答正文；本 SKILL 调用它 |

---

## 核心流程

```
1. 搜索热门问题（可选，或用户直接给 URL）
      ↓
2. 检查可答状态（未答过 + WriteAnswerButton 存在）
      ↓
3. 制作层写内容（用 novel-writer / copywriting SKILL，或用户自备文本）
      ↓
4. 发布前人设检查（有 Profile 时）
      ↓
5. zhihu_answer.py --exec 发布
      ↓
6. 发布后留痕（persona_gate record + publish-log record）
```

---

## Step 1：搜索热门问题（可选）

用已登录的 ZhihuProfile 搜索问题，直接访问候选页取真实回答数（搜索结果元数据不准）：

```python
page.goto("https://www.zhihu.com/search?type=question&q=<关键词>", wait_until="networkidle")
# 直接访问候选问题页取真实数据
page.goto("<问题URL>", wait_until="domcontentloaded")
import re
m = re.search(r'(\d[\d,]*)\s*个回答', page.inner_text("body"))
ans_count = int(m.group(1).replace(',', '')) if m else 0
```

> `zhihu_answer.py` 目前不含搜索功能，搜索用临时脚本或用户直接给 URL（逻辑见 `references/commands.md` §6）。

---

## Step 2：检查可答状态

```python
has_write = page.locator(".WriteAnswerButton").count() > 0
already_answered = page.evaluate("""
    () => Array.from(document.querySelectorAll('button'))
               .some(b => (b.innerText||'').trim() === '编辑回答')
""")
can_answer = has_write and not already_answered
```

> ⚠️ 每个用户在同一问题只能回答一次。已答的问题显示「编辑回答」而非「写回答」。
> 对已答问题不要重复发布，否则进入编辑旧答案流程（发布按钮变为「提交修改」）。

---

## Step 3：制作层写内容

回答正文属于制作层，**用制作层 SKILL 写**（`novel-writer` 或 `copywriting`），也可用用户提供的文本。
内容存为 `outputs/主题名/answer_<问题ID>.md`。

写作要点（恐怖/悬疑题材示例）：第一人称、冷静克制、暗示>直白；短段落多换行适配手机；
开篇 500 字内建立世界观 + 第一个恐怖节点；文末加"本故事纯属虚构"。

---

## Step 4：发布前人设检查

```bash
cd <项目根> && python skills/shared/scripts/persona_gate.py check --score <评分>
# 始终退出码 0；低于 80 分时告知偏离点，但不阻断用户发布
```

---

## Step 5：发布命令

只有收到当前账号、问题和正文版本的单次明确提交授权，且平台允许时才可使用执行模式。默认人工交接。

执行 `--exec` 前，核对操作账号、目标问题及最终正文，获得本次发布的明确批准。

```bash
# 联网页面预检（默认，不真正发布；需事先授权访问问题页）
cd <项目根> && python skills/shared/scripts/zhihu_answer.py \
    --question <问题URL> --content-file <回答内容.md>

# 正式发布
cd <项目根> && python skills/shared/scripts/zhihu_answer.py \
    --question <问题URL> --content-file <回答内容.md> --exec

# 调试模式（有头浏览器，首次校验选择器时用）
cd <项目根> && python skills/shared/scripts/zhihu_answer.py \
    --question <问题URL> --content-file <回答内容.md> --exec --headed
```

---

## 交互检查

只使用账号本人获准操作的页面。若编辑器入口不可见或平台要求额外验证，停止并交给操作者核对。提交前检查可见编辑器的内容，确认同一版本的审核和提交授权仍有效。未知结果只查回原件。

## 核心实现：核对正文并提交

脚本选择可见的回答编辑器，使用原生点击取得焦点，按系统全选快捷键清空旧稿。
正文采用软换行输入，再读回编辑器内容核对。读回文本与输入一致后才进入提交步骤。

提交时查找含「发布回答」或「提交修改」的可见、启用按钮，使用 Playwright 原生点击。
点击后核对同一问题的新回答地址、回答作者及正文。正式发布前登记操作 ID，预检返回的 `accountId` 可通过 `--expected-account-id` 限定提交账号。
同一账号再次提交同一问题和正文时，返回原操作状态。使用
`skills/shared/scripts/zhihu_answer.py --operation-status <ID>` 可直接查询本地记录。
状态为 `unknown` 时，保留原操作 ID，取得读取授权后在操作账号的回答列表核对原问题及回答。


---

## Step 6：发布后留痕

```bash
cd <项目根> && python skills/shared/scripts/persona_gate.py record \
    --topic <主题> --profile <画像> --score <评分> --verdict <pass|warn>

cd <项目根> && python skills/builtin/skill-publish-log/scripts/log.py record \
    --platform 知乎 --title <问题标题> --profile <画像> \
    --operation-id <已核实的操作编号> --skill-source zhihu-answer
```

---

## 批量发布多个问题

1. 列出每个问题的链接和对应稿件，确认当前账号可以作答。
2. 分别准备候选内容，逐篇核对版本、账号、审批和允许的动作。
3. 同一浏览器会话逐题处理。平台提示限额、验证或失败时停止，按原操作核实并交还操作者决定。

---

## 已知限制与风险

| 问题 | 说明 |
|---|---|
| 同一问题只能回答一次 | 检查 `can_answer` 过滤，已答的跳过 |
| 知乎 Draft.js 编辑器 | 只支持纯文本段落，Markdown `**加粗**` 不渲染、会原样显示星号 |
| 页面遮挡 | 先由操作者确认页面内容和可用入口 |
| 发布按钮视口外 | Playwright 原生点击会滚动到可操作位置 |
| 平台限制 | 遇到验证或限额时暂停，保留原操作编号 |
| 登录态 | 读 `~/.easel-browser-profiles/ZhihuProfile`；未登录时输出 `未登录知乎` 并退出 |

---

## 依赖与验证

```bash
python skills/shared/scripts/zhihu_answer.py --selftest              # 脚本自测（不启浏览器）
python skills/shared/scripts/account_stats.py check                  # playwright 环境
python skills/shared/scripts/web_publisher.py whoami --platform zhihu # 知乎登录态
```
