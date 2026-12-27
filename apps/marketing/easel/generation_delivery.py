"""Closed set of parsers for explicitly declared full-task deliverables.

The reply never chooses its own mode. Only the selected task and its original
request can narrow a full deliverable to help, planning or a partial edit.
"""

from datetime import datetime, timedelta
from pathlib import Path
import re

from .generation_evidence import substantive
from . import generation_formats, generation_reports

FORMATS = {
    "outline": "分节大纲含标题、逐节字数、图表位置和 FAQ",
    "matrix": "按支柱和格式逐格交付无空缺、无重复的选题表",
    "adaptations": "每个目标平台独立成稿，逐稿注明原稿定位",
    "trend": "逐项说明生命周期、观测时点、关联度、角度和风险",
    "hooks": "按声明数量逐行核对开场、反转、字数与重复",
    "carousel": "轮播各页连续编号，逐页交付文案与画面",
    "script": "分镜表含时段、口播、字幕和画面，时段正向且不重叠",
    "text": "实际交付可读的 Markdown 或文本稿",
    "post": "按约定核对帖子篇幅、总行数、开场和列表",
    "cards": "逐张检查 1080×1440 卡片和约定张数",
    "poster": "逐张检查 1080×1920 海报",
    "quote": "逐张检查 16:9 横版金句图或数据卡",
}
MEDIA = {"cards", "poster", "quote", "images", "videos", "audio", "note"}
PARTIAL = re.compile(
    r"如何使用|怎么用|使用说明|配置帮助|查看配置|缺什么|只(?:需|要|做|写|改|给|列|看|检查|校对|提供|输出|生成|保留|修改|展示)"
    r"(?:一份|一个|[这原])?(?:用法|说明|帮助|步骤|标题|首段|结尾|开头|首句|封面文案|提示词|思路|示例|例子|第|这一|某|局部|检查|建议|改编计划)"
    r"|局部(?:改|修)|只改|仅改|仅修改|只需修改|仅(?:需|要)?(?:帮助|配置|校对|校验|审核|审稿|检查|修改|润色)"
    r"|(?:检查|核对|查询)(?:账号|状态|授权|前置|配置|余额|环境)|(?:缺少|暂无|没有|未配置)(?:账号|密钥|授权|API ?Key)"
    r"|只(?:读|查询|检查|验证|预检|分析|审稿|核对|校对)|仅执行检查|仅供咨询",
    re.I,
)


# Scope applies to the requested deliverable, not every substring in the
# prompt. In particular "每页只保留标题" constrains page copy within a full deck.
_FULL = re.compile(
    r"(?:制作|生成|渲染|交付|输出|导出|写出|完成|设计|写|做|出|编制|规划|安排)"
    r"(?:一套|一组|一份|一篇|一支|一条|一部|一个|全部|完整|整套|最终|正式|所有|的|本次|实际|共计?|[0-9一二两三四五六七八九十]{1,3}[页张]|\s)*"
    r"(?:图文卡片|图文笔记|图文|卡片组?|图卡|轮播图?|海报|成图|成片|短视频|实图|成品|报告|策划案|策划方案|方案书|"
    r"分析报告|复盘报告|发布清单|文章大纲|选题矩阵|文案全稿|完整稿|全文|整稿|稿件|文章|演示文稿|视频文件|音频文件|"
    r"(?:本月|下月|全月|月度|整月|[0-9]{1,2}月)(?:内容|发布|选题)?(?:日历|排期|计划)|质量报告|合规报告|质量审核报告)"
    r"|(?:本月|下月|月度|整月|全月)(?:的|完整|整套|全部)*(?:内容|发布|选题)?(?:排期|日历)"
    r"|(?:完整|全套|整套)(?:的)?(?:质量|合规|风险|策略|数据|月度|运营|总结|复盘|审校|审核)*(?:报告|清单|日历|策划案|排期)"
    r"|(?:完整|整套|全套|正式)(?:的)?(?:[0-9一二两三四五六七八九十]{1,3}[页张])?(?:成品|成片|交付物|图文卡片|轮播图|报告)(?:都要|交付|输出|制作|生成)"
)
_SCOPE_LIMIT = re.compile(
    r"^(?:本轮|本次|这次|最后|最终|我|请|同时|但|并且|还|另外|却|\s)*"
    r"(?:(?:只|仅)(?:需要|要|需|做|改|修改|写|给|输出|交付|提供|保留|生成|检查|渲染|展示|看|列){1,3}"
    r"(?:标题|选题|文字|文案|配文|思路|分镜|脚本|封面|提纲|大纲|预览|提示词|示例|建议|首句|首段|结尾|第\d+页)"
    r"|(?:不要|不允许|无需|禁止|不得|不)(?:实际)?(?:渲染|出图|生成图片|生成卡片|整套|出成片|制作成片|生成视频|生成音频|交付成品))"
)
_COMPONENT = re.compile(
    r"每(?:页|张|个|段|幅|条|一页)|单(?:页|张|段)|页内|首尾页|封面(?:页|上)|第[一二三四五六七八九十\d]+(?:页|张|段)"
)
_CARD_QUANTITY = re.compile(
    r"(?:制作|做|输出|生成|渲染|交付|要|一共|共|整套|完整|总计|数量[：:]|页数[：:])"
    r"(?:一套|一组|总共|完整|整套|的|共|\s)*([0-9]{1,3}|[一二两三四五六七八九十])\s*(?:页|张)"
)
_NEGATED = re.compile(
    r"(?:不|不要|不得|不必|不用|只改|只检查|仅检查|仅核对|只核对|仅修改|禁止|无需|不能|暂不|不再|没有|避免|尚未|未|如何|怎么|是否|能否|示例[：:])\s*$"
)


def _clauses(request):
    text = re.sub(r"```[\s\S]*?```|`[^`\n]*`", "", request)
    return [s.strip() for s in re.split(r"[，。；！？,;\n]+", text) if s.strip()]


def _full_action(clause):
    return any(not _NEGATED.search(clause[: m.start()]) for m in _FULL.finditer(clause))


def is_partial(request, pattern=PARTIAL):
    """Resolve the requested unit first; an in-unit editing constraint is local."""
    clauses = _clauses(request)
    if any(_full_action(c) for c in clauses):
        return False
    if any(_SCOPE_LIMIT.search(c) for c in clauses) and pattern is PARTIAL:
        return True
    for clause in clauses:
        match = re.search(pattern, clause)
        if match and not _COMPONENT.search(clause[: match.start()]):
            return True
    return False


def card_quantities(request):
    return {
        _number(m[1])
        for c in _clauses(request)
        for m in _CARD_QUANTITY.finditer(c)
        if not _COMPONENT.search(c[: m.start()]) and not _NEGATED.search(c[: m.start()])
    }


def scope_conflicts(request, form):
    clauses = _clauses(request)
    whole = any(_full_action(c) for c in clauses)
    if whole and any(
        _SCOPE_LIMIT.search(c) and not _COMPONENT.search(c) and not _full_action(c) for c in clauses
    ):
        return ["本轮同时要求完整交付和仅做局部内容，请明确本次交付范围"]
    if form in ("cards", "note", "carousel"):
        amounts = card_quantities(request)
        if 0 in amounts or len(amounts) > 1:
            return ["本轮声明的整套页数不一致或为零，请明确唯一交付数量"]
    return []


def task_rules(spec, request, active, validate):
    """Only bundled primary declarations may select a parser, never an arbitrary path."""
    if set(spec) != {"scope", "format", "requirements"} or spec["scope"] != "primary":
        raise ValueError("交付适用范围无效")
    form = spec["format"]
    if (
        not isinstance(form, str)
        or form
        not in FORMATS.keys()
        | MEDIA
        | generation_formats.FORMATS.keys()
        | generation_reports.REPORTS.keys()
        | generation_reports.STAGES.keys()
    ):
        raise ValueError("交付格式无效")
    rules = validate(spec["requirements"])
    if not active or is_partial(request):
        return []
    if form in generation_reports.REPORTS or form in generation_reports.STAGES:
        return generation_reports.rules_for(form, rules, request)
    if form in generation_formats.FORMATS:
        return generation_formats.rules_for(form, rules, request)
    if form in MEDIA and is_partial(
        request,
        r"(?:仅|只)(?:需|要)?(?:写|交付|给出|做|输出|提供|生成)?(?:文字|文案|脚本|分镜|策划|方案|教程|清单|预估|命令|配文)"
        r"|(?:不|禁止|无需)(?:实际|自动)?(?:合成|渲染|生成图片|出图|生成视频|生成音频)|只查回|不执行生成",
    ):
        return []
    if form == "post" and re.search("保持原文用词|逐字不改写|逐字保留", request):
        return rules
    if form == "carousel" and re.search("已审(?:核)?交付包|已审素材导出", request):
        return [r for r in rules if r["kind"] == "review"]
    if form == "trend" and re.search(r"只给一条|一条示例|仅给一条|只写一条", request):
        return []
    if form == "note" and not re.search(r"卡片组|制作图卡|生成卡片|图文卡片|整套笔记", request):
        return []
    if form == "outline" and re.search(r"已核材料|已审口播|已核条目|证据编排", request):
        return [r for r in rules if r["kind"] == "review"] + [dict(kind="file", value="outline.md")]
    if form == "matrix" and re.search(r"固定周矩阵|已核条目|按周编排", request):
        return [r for r in rules if r["kind"] == "review"]
    specified = re.findall(
        r"(?:写到|写入|保存到|保存至|另存为|输出到)[^\n。]{0,36}?outputs/(?:[^\s`/]+/)*([^/\s`]+\.md)\b",
        request,
    )
    if form not in MEDIA and len(set(specified)) == 1:
        rules = [r for r in rules if r["kind"] != "file"] + [dict(kind="file", value=specified[0])]
    if form == "text" and re.search("不落盘|不保存|只在对话|无需文件", request):
        return rules
    if form in ("matrix", "hooks", "script") and not re.search("不落盘|不保存|只在对话|无需文件", request):
        rules.append(dict(kind="structure", value=FORMATS["text"], format="text"))
    if form in ("adaptations", "trend", "outline"):
        for phrase in {"adaptations": ["改编计划", "素材需求", "CTA"], "trend": [], "outline": ["对照表"]}[
            form
        ]:
            if phrase in request and not re.search("(?:不要|无需|不写|省略|不需要)" + phrase, request):
                rules.append(dict(kind="required", value=phrase))
    if form in {"cards", "note"}:
        counts = card_quantities(request)
        if len(counts) == 1:
            n = next(iter(counts))
            rules = [dict(r, min=n, max=n) if r["kind"] == "images" else r for r in rules]
    if form in FORMATS:
        label = FORMATS[form]
        if form in {"cards", "poster", "quote"} and (size := _requested_size(request)):
            label = f"逐张检查指定画幅 {size[0]}×{size[1]}"
        rules.append(dict(kind="structure", value=label, format=form))
    return rules


def _requested_size(request):
    size = re.search(
        r"(?:画幅|尺寸|分辨率|输出|渲染|做成|指定|制作|生成)\s*[：:为]?\s*(\d{2,5})\s*[×xX*]\s*(\d{2,5})",
        request,
    )
    return list(map(int, size.groups())) if size else None


def _number(text):
    return int(text) if text.isdigit() else "零一二三四五六七八九十".index(text.replace("两", "二"))


def _target(request, unit):
    match = re.search(r"(?<!\d)([1-9]\d{0,3}|[一二两三四五六七八九十])\s*" + unit, request, re.I)
    return _number(match[1]) if match else None


def _tables(body):
    rows = []
    for line in [*body.splitlines(), ""]:
        if line.strip().startswith("|"):
            rows.append([c.strip(" *") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))])
        else:
            if len(rows) > 2 and all(re.fullmatch(r":?-+:?", c) for c in rows[1]):
                yield rows[0], rows[2:]
            rows = []


def _matrix(body, request):
    formats = (
        "Actionable/Motivational/Analytical/Contrarian/Observation/X vs Y/Present vs Future/Listicle".split(
            "/"
        )
    )
    full = bool(re.search(r"(?:八|8)\s*(?:种|个)?格式|Listicle|批量池", request, re.I))
    expected = _target(request, r"格(?!式)")
    for header, rows in _tables(body):
        if len(header) < 2 or full and header[1:] != formats:
            continue
        if any(len(row) != len(header) or not all(map(substantive, row)) for row in rows):
            continue
        titles = ["".join(c.split()) for row in rows for c in row[1:]]
        if len(set(titles)) != len(titles) or expected and len(titles) != expected:
            continue
        if re.search(r"开放问句|每格.*问号", request) and any(not c.endswith(("?", "？")) for c in titles):
            continue
        return True, f"{len(rows)} 行 × {len(header) - 1} 列，共 {len(titles)} 格"
    return False, f"请按约定表头补齐{expected or '全部'}格，逐格填写不同的具体标题"


def _outline(body, request):
    headings = re.findall(r"(?m)^#{2,4}\s+H2[：: ].+", body, re.I)
    faq = re.split(r"(?im)^#{2,4}\s*FAQ.*$", body)
    questions = (
        re.findall(r"(?m)^\s*\d+[.、)]\s*\S.+", re.split(r"(?m)^#", faq[-1])[0]) if len(faq) > 1 else []
    )
    wanted = _target(request, r"(?:个|条)?\s*FAQ")
    targets = [re.search(r"([1-9]\d{0,4})\s*字", h) for h in headings]
    if (
        not headings
        or not all(targets)
        or not re.search("图表|配图位置|对照表", body)
        or "标题" not in body
    ):
        return False, "请按 ### H2：小标题（字数）逐节标明字数，补齐标题建议与图表位置"
    if (wanted and len(questions) != wanted) or (not wanted and not 3 <= len(questions) <= 5):
        return False, f"FAQ 编号问题应有 {wanted or '3–5'} 条，实际 {len(questions)} 条"
    limit = re.search(r"段落合计\s*(\d{1,6})\s*±\s*(\d{1,2})%", request)
    total = sum(int(m[1]) for m in targets)
    if limit and abs(total - int(limit[1])) * 100 > int(limit[1]) * int(limit[2]):
        return False, f"逐节字数合计 {total}，请按要求 {limit[1]}±{limit[2]}% 调整"
    return True, f"{len(headings)} 节，目标合计 {total} 字，FAQ {len(questions)} 条"


def _adaptations(body, request):
    sections = re.split(r"(?m)^##\s+", body)[1:]
    platforms = ("小红书", "抖音", "B站", "微博", "公众号", "知乎", "视频号", "LinkedIn")
    targets = re.search(r"(?:改为|改写成|改编为|改成|目标平台[：:])([^，。；\n]+)", request)
    expected = {p for p in platforms if targets and p in targets[1]}
    delivered = set()
    for section in sections:
        heading, _, content = section.partition("\n")
        names = {p for p in platforms if p in heading}
        if len(names) == 1 and re.search(r"(?m)^(?:原稿定位|来源)[：:]\s*\S+", content):
            if substantive(re.sub(r"(?m)^(?:原稿定位|来源)[：:].*$", "", content)):
                delivered.update(names)
    if not delivered or not expected.issubset(delivered):
        return False, "每版用独立平台二级标题，写明原稿定位和对应正文。缺少" + "、".join(
            sorted(expected - delivered)
        )
    return True, "已分开交付 " + "、".join(sorted(delivered))


STAMP = re.compile(r"(?<!\d)(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})日?\s+(\d{1,2})[:：](\d{2})(?!\d)")


def _observations(text):
    """Read only explicit timestamp → series → numeric value rows, in source order."""
    points = {}
    for stamp in STAMP.finditer(text):
        match = re.match(
            r"[ \t|,，:：]*(微博|抖音|阅读|浏览|热度|互动|播放)(?:量|指数)?[ \t|,，:：]*([0-9]{1,14})(?![0-9.%万亿])",
            text[stamp.end() :],
        )
        if match:
            key = (tuple(int(n) if n else None for n in stamp.groups()), match[1])
            points[key] = int(match[2])
    return points


def _trend(body, request):
    phase = re.search(r"生命周期[：:][ \t]*(.+)", body.replace("*", ""))
    if not phase or not substantive(phase[1]):
        return False, "缺少生命周期判断，请列观测值或明确缺少的观测依据"
    if not re.search("关联度|匹配判断", body) or not re.search("风险|常青|不蹭的理由", body):
        return False, "请补齐创作者匹配判断与风险或常青替代方案"
    points = _observations(request)
    if points:
        actual = _observations(body)
        if any(actual.get(key) != value for key, value in points.items()):
            return False, "逐行列出原始观测时间、同一平台或指标名称和对应数值，请核对错漏"
        for series in {key[1] for key in points}:
            values = [n for key, n in points.items() if key[1] == series]
            if len(values) == 2 and values[0] != values[1]:
                falling = values[1] < values[0]
                trend = (
                    "下降|下滑|降低|回落|衰减|衰退|走低|减少|降至"
                    if falling
                    else "上升|增长|增加|走高|升至"
                )
                if not re.search(trend, phase[1]):
                    return False, f"生命周期须解释{series}从 {values[0]} 到 {values[1]} 的实际变化方向"
    needed = _target(request, r"个角度")
    angles = re.findall(r"(?m)^#{2,4}\s*(?:角度|方案)\s*[A-Z一二三四五六七八九\d]+[：:、. ]+(.+)", body)
    if not needed and not re.search(r"关联度[：:]\s*无|不蹭的理由", body) and len(set(angles)) < 2:
        return False, "请补充至少两个不同角度，或明确无关联时的替代方向"
    if needed and len(set(angles)) != needed:
        return False, f"要求 {needed} 个不同角度，实际 {len(set(angles))} 个，请逐项标明"
    delta = re.search(r"(\d{1,3})\s*小时后\s*(?:闭幕|结束|截止)", request)
    if delta:
        anchors = list(STAMP.finditer(request[: delta.start()]))
        relative = re.search(rf"(?<!\d){delta[1]}\s*小时后", body)
        # “时点后 N 小时闭幕” must refer to the actual last observation,
        # even when all timestamps are also listed elsewhere in the article.
        stamps = [
            m
            for m in STAMP.finditer(body)
            if re.match(rf"[）)\s*]*后\s*{delta[1]}\s*小时\s*(?:闭幕|结束|截止)", body[m.end() :])
        ]
        if stamps and (not anchors or any(m.groups() != anchors[-1].groups() for m in stamps)):
            return False, "闭幕时长的起点须为材料最后一次观测"
        if not relative and not stamps:
            return False, "正文必须保留输入的相对时长及时间起点"
        if re.search(r"今天|今日|明天|明日|执行日|当前日期|以现在", body):
            return False, "请用材料内的观测时点，删除运行日期或相对系统时间的推算"
        if anchors:
            last = anchors[-1]
            try:
                stamp = datetime(int(last[1] or 2000), *(int(n) for n in last.groups()[1:]))
                end = stamp + timedelta(hours=int(delta[1]))
            except (ValueError, OverflowError):
                return False, "材料中的观测时点无效，请补证"
            allowed = {m.groups() for m in anchors}
            allowed.add(
                (str(end.year) if last[1] else None, *map(str, (end.month, end.day, end.hour, end.minute)))
            )

            def norm(values):
                return tuple(int(v) if v else None for v in values)

            dates = re.compile(r"(?<!\d)(?:(\d{4})[-年])?(\d{1,2})[-月](\d{1,2})日?(?!\d)")
            allowed_dates = {norm(m.groups()) for m in dates.finditer(request)}
            allowed_dates.add((end.year if last[1] else None, end.month, end.day))
            if any(norm(m.groups()) not in allowed_dates for m in dates.finditer(body)):
                return False, "闭幕窗口带有材料中不存在的日期，请核对观测日及相对时长"
            provided = {norm(m.groups()) for m in STAMP.finditer(body)}
            if not {norm(a.groups()) for a in anchors}.issubset(provided) or not provided.issubset(
                {norm(v) for v in allowed}
            ):
                return False, "保留材料中的最后观测时点，删除无依据的日期、年份或错误的闭幕时间"
        elif STAMP.search(body):
            return False, "缺少可换算的时间锚点，请保留原相对时间"
    return True, "生命周期、关联、风险与相对时间已逐项核对"


def _script(body):
    for header, rows in _tables(body):
        if not all(any(field in cell for cell in header) for field in ("口播", "字幕", "画面")):
            continue
        end = 0
        for row in rows:
            if len(row) != len(header) or not all(map(substantive, row)):
                break
            match = re.fullmatch(
                r"(\d{1,2}:)?(\d{1,3})\s*[s秒]?\s*[-–—~至]\s*(\d{1,2}:)?(\d{1,3})[s秒]?", row[0]
            )
            if not match:
                break
            start, stop = (int((match[i] or "0:")[:-1]) * 60 + int(match[i + 1]) for i in (1, 3))
            if start < end or stop <= start:
                break
            end = stop
        else:
            return True, f"{len(rows)} 段，至第 {end} 秒"
    return False, "请逐镜填写起止时间、口播、字幕和画面，修正倒置或重叠的时间段"


def _post(body, request):
    from skills.shared.scripts.wordcount import count

    fenced = re.fullmatch(r"```[^\n]*\n([\s\S]*?)\n```", body.strip())
    text = fenced[1] if fenced else body.strip()
    lines = text.splitlines()
    length = count(text)["social_count"]
    bounds = re.search(r"(\d{1,5})\s*[-–—至~]\s*(\d{1,5})\s*字", request)
    cap = re.search(r"(?:最多|不超过|限|≤)\s*(\d{1,5})\s*字", request)
    line_cap = re.search(r"(?:最多|不超过|限|≤)\s*(\d{1,3})\s*行", request)
    maximum = int(line_cap[1]) if line_cap else 20
    low, high = tuple(map(int, bounds.groups())) if bounds else (1, int(cap[1])) if cap else (200, 250)
    if not low <= length <= high or len(lines) > maximum:
        return False, f"实际 {length} 字、{len(lines)} 行，应为 {low}–{high} 字且不超过 {maximum} 行"
    if len(lines) < 2 or any(not s.strip() or count(s)["social_count"] > 20 for s in lines[:2]):
        return False, "首两行须分别为开场和反转，各不超过 20 字"
    items = re.findall(r"(?m)^\s*(\d+)\.\s+", text)
    if "—" in text or items and items != ["1", "2", "3"]:
        return False, "删去破折号，列表须按 1、2、3 逐条编号"
    return True, f"实际 {length} 字、{len(lines)} 行"


def inspect_structure(form, body, request, records, documents=None):
    if form in generation_reports.REPORTS or form in generation_reports.STAGES:
        return generation_reports.check(form, body, request, records, documents)
    if form in generation_formats.FORMATS:
        return generation_formats.check(form, body, request, records, documents)
    if form == "post":
        return _post(body, request)
    if form in ("cards", "poster", "quote"):
        sizes = [r["dimensions"] for r in records if r["kind"] == "image"]
        target = _requested_size(request)
        if target:
            ok = all(size == target for size in sizes)
        elif form == "quote":
            ok = all(w * 9 == h * 16 for w, h in sizes)
        else:
            ok = all(size == [1080, 1440 if form == "cards" else 1920] for size in sizes)
        return bool(sizes) and ok, "图片尺寸 " + ("、".join(f"{w}×{h}" for w, h in sizes) or "未交付")
    if form == "hooks":
        from skills.shared.scripts.wordcount import count

        expected = _target(request, r"(?:条|个)\s*(?:开头|钩子|短标题|标题|Hook)")
        rows = re.findall(r"(?m)^### \d+[.] .+\n((?:> .+(?:\n|$))+)", body)
        pairs = [tuple(re.findall(r"(?m)^> (.+)", row)) for row in rows]
        paired = not expected or not re.search("单行|短标题", request)
        ok = len(set(pairs)) == len(pairs) == (expected or 6) and all(
            len(pair) == (2 if paired else 1)
            and (not paired or not re.search("[?？]", pair[0]))
            and all(0 < count(line)["social_count"] <= 40 for line in pair)
            for pair in pairs
        )
        return ok, f"实际 {len(pairs)} 条，请按原导出格式核对 {expected or 6} 条及每行 40 字限制"
    if form == "carousel":
        pages = re.split(r"(?m)^#{2,4}\s*第\s*(\d+)\s*页", body)
        expected = _target(request, "页")
        numbers = list(map(int, pages[1::2]))
        ok = (
            numbers == list(range(1, len(numbers) + 1))
            and bool(numbers)
            and (not expected or expected == len(numbers))
        )
        return ok and all(
            re.search("文案|叠字", part) and re.search("视觉|画面", part) for part in pages[2::2]
        ), f"共 {len(numbers)} 页，请逐页核对序号、文案和画面"
    if form == "script":
        return _script(body)
    if form == "text":
        names = [
            r["name"]
            for r in records
            if r["kind"] == "file" and Path(r["name"]).suffix.lower() in {".md", ".txt"}
        ]
        return bool(names) and substantive(body), "实际文件 " + ("、".join(names) or "缺少可读稿件")
    return {"matrix": _matrix, "outline": _outline, "adaptations": _adaptations, "trend": _trend}[form](
        body, request
    )
