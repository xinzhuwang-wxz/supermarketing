"""Versioned built-in editing methods. The runnable vocabulary is closed and has no tool access."""

import re

from .skills_flow.graph import digest, require
from .skills_flow.plugins import Plugin


OPTIONS = [
    dict(level=1, key="spacing", label="偏好 · 清理行首尾空白"),
    dict(level=1, key="paragraph", label="偏好 · 按句分段"),
    dict(level=1, key="punctuation", label="偏好 · 规范中文标点"),
    dict(level=1, key="pipeline", label="偏好 · 整理后分段"),
    dict(level=2, key="lead", label="策略 · 原文导读先行"),
    dict(level=2, key="direct", label="策略 · 删除固定寒暄开场"),
    dict(level=3, key="abstract", label="技能 · 重点摘录 v1"),
    dict(level=3, key="tutorial", label="技能 · 教程动作索引摘录"),
    dict(level=4, key="editorial", label="流程 · 自定编排步骤"),
]
LEVELS = {row["key"]: row["level"] for row in OPTIONS}
DEFAULT_STEPS = ["spacing", "lead", "paragraph"]
ABSTRACT = dict(
    kind="rsi.abstract",
    version=1,
    maxSentences=2,
    maxChars=100,
    cues=["影响", "变化", "新增", "限制", "原因", "结果", "风险", "条件", "将于", "需要"],
)
TUTORIAL_INDEX = dict(
    version=2,
    weights={"按下": 3, "插入": 3, "旋转": 3, "拧紧": 3, "对齐": 3, "松开": 3,
             "安装": 2, "取出": 2, "确认": 1, "检查": 1, "操作": 1},
)
GREETINGS = ["大家好，欢迎回来。", "大家好，欢迎来到本期节目。", "大家好，欢迎阅读。"]
TYPES = {1: "preference", 2: "strategy", 3: "skill", 4: "workflow"}


def snapshot(key, steps=None):
    require(isinstance(key, str) and key in LEVELS, "未安装此改进方法")
    if key == "editorial":
        chain = DEFAULT_STEPS if steps is None else steps
        require(
            isinstance(chain, list)
            and 2 <= len(chain) <= 4
            and all(s in ("spacing", "lead", "abstract", "paragraph") for s in chain)
            and len(set(chain)) == len(chain)
            and len(set(chain) & {"lead", "abstract"}) == 1,
            "子流程仅可编排已安装的本地步骤，导读和重点摘录二选一",
        )
    else:
        require(steps is None, "只有编排流程可指定步骤")
        chain = [key]
    obj = dict(key=key, type=TYPES[LEVELS[key]], revision=1, steps=chain, permissions=[], costFen=0)
    if "direct" in chain:
        obj["openings"] = list(GREETINGS)
    if "tutorial" in chain:
        obj.update(index=TUTORIAL_INDEX, skill=ABSTRACT)
    if "abstract" in chain:
        obj["skill"] = ABSTRACT
    return dict(obj, digest=digest(obj))


def verify(obj):
    require(
        obj == snapshot(obj["key"], obj["steps"] if obj["key"] == "editorial" else None),
        "本机规则快照已变化，请恢复原版本或重新实验",
        409,
    )


def excerpt(paragraphs, key, index_spec=None):
    """Select whole sentences without cutting quotations, limits, figures or attributions."""
    choices = []
    for index, paragraph in enumerate(paragraphs):
        if any(c in paragraph for c in '“”「」"'):
            continue
        for sentence in re.split(r"(?<=[。！？])", paragraph):
            sentence = sentence.strip()
            if not sentence or len(sentence) > ABSTRACT["maxChars"] or "\n" in sentence:
                continue
            if key == "lead":
                return index, "导读｜" + sentence
            score = sum(c in sentence for c in ABSTRACT["cues"])
            choices.append((score, index, sentence))
    if not choices:
        return None
    if index_spec:
        # Only index the current draft. No record or snippet crosses an account or run boundary.
        weights = index_spec["weights"]
        postings = {term: [i for i, (_, _, text) in enumerate(choices) if term in text] for term in weights}
        scores = [0] * len(choices)
        for term, positions in postings.items():
            for i in positions:
                scores[i] += weights[term]
        choices = [(scores[i], paragraph, text) for i, (_, paragraph, text) in enumerate(choices) if scores[i]]
        if not choices:
            return None
    best = max(choices, key=lambda entry: entry[0])[1]
    ranked = sorted((c for c in choices if c[1] == best), key=lambda entry: -entry[0])
    selected = {c[2] for c in ranked[: ABSTRACT["maxSentences"]]}
    return best, "重点摘录\n" + "\n".join(
        "· " + s for s in dict.fromkeys(c[2] for c in choices if c[1] == best and c[2] in selected)
    )


def execute(title, paragraphs, version):
    verify(version)
    paragraphs = list(paragraphs)
    for step in version["steps"]:
        if step == "direct" and paragraphs:
            # Keep the paragraph and its source anchors. Never remove a whole sourced paragraph.
            opening = paragraphs[0].lstrip()
            for phrase in version["openings"]:
                if opening.startswith(phrase) and (rest := opening[len(phrase):].lstrip()):
                    paragraphs[0] = rest
                    break
        if step in ("spacing", "pipeline"):
            title = title.strip()
            paragraphs = ["\n".join(line.strip() for line in p.split("\n")) for p in paragraphs]
        if step in ("punctuation", "pipeline"):
            paragraphs = [
                re.sub(
                    r"(?<=[一-鿿])([,!?])(?=[一-鿿])", lambda m: {",": "，", "!": "！", "?": "？"}[m[1]], p
                )
                if not any(c in p for c in '“”「」"')
                else p
                for p in paragraphs
            ]
        if step in ("paragraph", "pipeline"):
            paragraphs = [
                re.sub(r"(?<=[。！？])(?=[一-鿿])", "\n\n", p) if not any(c in p for c in '“”「」"') else p
                for p in paragraphs
            ]
        if step in ("lead", "abstract", "tutorial"):
            selected = excerpt(paragraphs, step, version.get("index"))
            if selected:
                index, summary = selected
                paragraphs[index] = summary + "\n\n" + paragraphs[index]
    return title, paragraphs


def transform(content, key, version=None):
    title, paragraphs = execute(
        content["title"], content.get("paragraphs") or [content["body"]], version or snapshot(key)
    )
    return dict(title=title, body="\n\n".join(paragraphs))


def abstract(ctx, inputs, config):
    body = inputs.get("body")
    require(
        isinstance(body, str) and body.strip() and isinstance(inputs.get("title", ""), str),
        "请提供标题和正文",
    )
    return transform(dict(title=inputs.get("title", ""), body=body), "abstract")


def abstract_plugin():
    return Plugin(
        kind=ABSTRACT["kind"],
        version=ABSTRACT["version"],
        label="持续改进 · 重点摘录",
        run=abstract,
        inputs=["title", "body"],
        outputs=["title", "body"],
        freeze=lambda cfg: ABSTRACT,
    )
