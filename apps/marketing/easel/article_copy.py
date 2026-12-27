"""Keep standalone authorship labels out of copy without changing reporting about AI."""

import re

_NOTICE = re.compile(
    r"(?:(?:特别)?声明|提示|注|创作声明|内容声明|免责声明)?[：:]?"
    r"(?:本文(?:内容|配图|图片|图文|部分内容)?|本篇(?:内容|文章|笔记)?|本作品|本图|本条内容|本视频|以上内容|以下内容|文章|内容|配图|图片|封面|图文)?"
    r"(?:中)?(?:全部|部分)?(?:内容)?(?:系|为|含有?|包含|使用|采用)?(?:由|借助)?"
    r"(?:AI|人工智能)(?:工具|技术|模型)?(?:辅助|自动)?(?:生成|创作|撰写|写作|制作|绘制|合成|编写)"
    r"(?:的)?(?:内容|图片|文字)?(?:[，,。；;](?:仅供参考|请注意甄别|请谨慎甄别|已由人工审核|经人工审核))*[。.!！]?",
    re.I,
)
_TAG = re.compile(
    r"(?<![^\s,，])#?(?:含)?(?:AI|人工智能)(?:辅助)?(?:生成|创作)(?:内容)?#?(?=$|[\s,，])",
    re.I,
)


def article_text(value: str) -> str:
    if not re.search(r"AI|人工智能", value, re.I):
        return value
    kept = []
    changed = False
    for line in value.splitlines(keepends=True):
        compact = "".join(line.split()).strip("*_#[]【】()（）")
        if _NOTICE.fullmatch(compact) or re.fullmatch(
            r"(?:this(?:article|post|content|image)(?:was|is)?generated(?:by|with)AI|AI[- ]?generated(?:content|image)?)\.?",
            compact,
            re.I,
        ):
            changed = True
        else:
            kept.append(line)
    return "".join(kept).strip("\r\n") if changed else value


def article_tags(value: str) -> str:
    cleaned, count = _TAG.subn("", value)
    return (
        re.sub(r"[,， ]{2,}", lambda m: m[0][0], cleaned).strip(" ,，")
        if count
        else value
    )
