"""Field-local source checks before independent review. Dates never authorize standalone counts."""

from __future__ import annotations

from datetime import date, datetime
import re
from unicodedata import normalize


_DAY = re.compile(
    r"(?<!\d)(?P<year>\d{4})\s*(?:年\s*(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*[日号]"
    r"|(?P<sep>[-/.])\s*(?P<m>\d{1,2})\s*(?P=sep)\s*(?P<d>\d{1,2})(?!\d))"
)
_DIGITS = "零一二三四五六七八九"
_UNIT = r"(?:万|亿)?(?:美元|人民币|欧元|港元|日元|元|块钱|分钟|小时|秒钟|秒|公斤|千克|克|厘米|毫米|米|次|人|只|名|台|件|个|款|天|岁|倍|套|场|年|月|日|周|万|亿|%)"
_VALUE = re.compile(
    r"(?:(?P<prefix>[$¥€])\s*)?(?P<value>[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?|"
    r"[零〇一二两三四五六七八九十百千]+(?=\s*" + _UNIT + r"))\s*(?P<unit>" + _UNIT + r")?"
)


def _day(match):
    try:
        return date(
            int(match["year"]), int(match["month"] or match["m"]), int(match["day"] or match["d"])
        ).isoformat()
    except ValueError:
        return None


def _amount(match):
    value = match["value"].replace(",", "").replace("两", "二").replace("〇", "零")
    if not value.isascii():
        subtotal, current = 0, 0
        for ch in value:
            if ch in "十百千":
                subtotal += (current or 1) * {"十": 10, "百": 100, "千": 1000}[ch]
                current = 0
            else:
                current = current * 10 + _DIGITS.index(ch)
        value = str(subtotal + current)
    unit = match["unit"] or ""
    prefix = {"$": "美元", "¥": "元", "€": "欧元"}.get(match["prefix"], "")
    return value, (prefix if not unit or prefix == unit else prefix + unit)


def _extract(text, *, claim=False):
    text = normalize("NFKC", text)
    days = [(_day(m), m.group()) for m in _DAY.finditer(text)]
    rest = _DAY.sub(" ", text)
    numbers = []
    for match in _VALUE.finditer(rest):
        amount = _amount(match)
        # Chinese classifiers are also idioms. Keep them as possible evidence for
        # a precise figure, and leave ambiguous prose to the independent editor.
        if (
            claim
            and not match["value"].isascii()
            and not amount[1].endswith(("元", "人民币", "块钱", "%", "分钟", "小时", "秒钟"))
        ):
            continue
        numbers.append((amount, match.group().strip()))
    return days, numbers


def findings(text, refs, sources, field):
    """Check the exact declared references for this field. Public dates retain the original local day."""
    problems = []
    valid = isinstance(refs, list) and refs and all(type(i) is int and 0 <= i < len(sources) for i in refs)

    def report(claim, reason):
        problems.append(dict(field=field, claim=claim, reason=reason, sourceRefs=refs if valid else []))

    if not valid or not isinstance(text, str) or not text.strip():
        report("", "内容为空或未给出有效来源编号")
        return problems
    evidence = []
    dates, values = set(), set()
    for i in refs:
        source = sources[i]
        published = source.get("published")
        if isinstance(published, str):
            try:
                stamp = datetime.fromisoformat(published.replace("Z", "+00:00"))
            except ValueError:
                pass
            else:
                dates.add(stamp.date().isoformat())
        for part in (source.get("title"), source.get("text")):
            if not isinstance(part, str):
                continue
            evidence.append(part)
            days, numbers = _extract(part)
            dates.update(d for d, _ in days if d)
            values.update(n for n, _ in numbers)
    days, numbers = _extract(text, claim=True)
    for day, quote in dict.fromkeys(days):
        if day not in dates:
            report(quote, "日期不存在或所引材料未支持这一整日，核对时间不能代替发布日期")
    for value, quote in dict.fromkeys(numbers):
        if value not in values:
            report(quote, "所引材料未支持该数字与单位组合")
    for quote in re.findall(r'“([^”]+)”|「([^」]+)」|"([^"]+)"', text):
        phrase = next(x for x in quote if x)
        if not any(phrase in part for part in evidence) and re.search(
            r"(?:说|称|写道|回复|表示|原话|直言|回应|原文|said)[：:，,\s]*[“「\"]" + re.escape(phrase),
            text,
            re.I,
        ):
            report(phrase, "直接引语未见于所引材料")
    return problems


def explain(issues):
    return [f"{x['field']}" + (f"「{x['claim']}」" if x["claim"] else "") + x["reason"] for x in issues]


def check_draft(story, draft):
    sources = story["sources"]
    issues = findings(draft.get("title"), draft.get("titleRefs"), sources, "标题")
    paragraphs = draft.get("paragraphs")
    refs = draft.get("refs")
    if not (
        isinstance(paragraphs, list)
        and paragraphs
        and isinstance(refs, list)
        and len(refs) == len(paragraphs)
    ):
        issues.append(dict(field="正文", claim="", sourceRefs=[], reason="请逐段提供来源"))
    else:
        for i, (paragraph, indices) in enumerate(zip(paragraphs, refs), start=1):
            issues.extend(findings(paragraph, indices, sources, f"第 {i} 段"))
    if draft.get("tags"):
        issues.extend(findings(draft["tags"], list(range(len(sources))), sources, "发布话题"))
    for index, image in enumerate(story.get("images", []), start=1):
        if image.get("caption"):
            indices = [image["source"]] if "source" in image else list(range(len(sources)))
            issues.extend(findings(image["caption"], indices, sources, f"图 {index} 图注"))
    return issues
