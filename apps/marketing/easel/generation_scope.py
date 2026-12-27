"""Resolve explicit writing commissions from instructions, never from a model's reply."""

import re

_LIMIT = r"(?:不超过|最多|上限(?:为|是)?|至多|≤|<=|限于)\s*([0-9]{1,7})\s*字?"
_ARTICLE = re.compile(
    r"(?:整稿|完整(?:的)?(?:稿件?|文章|正文)|全文|净?正文|全篇|整篇(?:文章)?|文章)"
    r"\s*[，,:：]?\s*(?:字数|篇幅)?\s*(?:要求|控制在|限制在)?\s*" + _LIMIT
    + r"|(?:写|交付|生成|起草|撰写)(?:一篇|一份)?\s*" + _LIMIT
    + r"\s*的?(?:完整的?)?(?:公众号)?(?:文章|整稿|稿件|正文)"
)
_SUMMARY = re.compile(
    r"(?:请执行\s*)?(?:/[a-zA-Z0-9_-]+[，,:：。\s]*)?(?:请|本次|这次|本轮|帮我)*"
    r"(?:(?:只|仅)(?:需|需要)?(?:交付|写|生成|提供|输出|做)?|单独(?:写|生成|交付|提供)?|独立)"
    r"(?:一份|一段|一个)?(?:分享)?摘要(?:委托)?(?:[，,:：\s]*" + _LIMIT + r")?[。！!\s]*"
)


def writing_scope(request, *, allow_summary=False):
    instruction = re.split(r"\n[ \t]*(?:原文|材料|素材)[：:]", request.strip(), maxsplit=1)[0]
    if allow_summary and (match := _SUMMARY.fullmatch(instruction)):
        return True, int(match[1]) if match[1] else None
    limits = [int(a or b) for a, b in _ARTICLE.findall(instruction)]
    return False, min(limits, default=None)
