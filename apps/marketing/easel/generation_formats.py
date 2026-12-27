"""Read-only file and planning checks for declared primary outputs.

Only byte-derived facts enter reports. Source documents stay with the caller.
"""

import base64
from html.parser import HTMLParser
from io import BytesIO
import json
from math import isfinite
from pathlib import Path
import re
from threading import Lock

from PIL import Image

from .generation_evidence import substantive

FORMATS = {
    "imageEdit": "读取处理后的图像及指定尺寸",
    "clips": "读取实际导出的视频切片",
    "brandDraft": "入驻访谈的已知情况、待答问题、素材清单和内容细节",
    "polish": "改后正文、五维评分算术和主要修改",
    "editVideo": "实交剪辑后的视频、指定静帧或多帧 GIF",
    "paper": "按选定交付形态核对论文图文稿或讲解成片",
    "productVisual": "商品视觉简报、提示词与本轮明确要求的实际成图",
    "mix": "混音文件只含一条音轨",
    "visualizer": "MP4 同时包含画面与原音轨",
    "dub": "配音与同名 SRT 字幕及有效时序",
    "asr": "与要求相符的有效字幕或转录文件",
    "translated": "有效的目标语言字幕文件和时间轴",
    "chapters": "章节目录与结构记录逐项一致，转录文本独立交付",
    "highlights": "切片清单逐项对应实际视频和有效起止时间",
    "reframe": "核对输出画幅及偶数像素",
    "transparent": "透明背景须为有透明区域且主体可见的 PNG",
    "html": "实际交付有可读内容或图形结构的 HTML",
    "report": "离线报告 HTML 内嵌图表且无远程脚本依赖",
    "conversion": "按输出要求交付 PDF、HTML 或 PNG",
    "graphic": "按模式交付 HTML、动态 GIF 或双方案 PNG",
    "paperPost": "post.md 标题不超过 20 字符，正文不超过 1000 字符，附原页 PNG",
    "paperVideo": "交付成片、有效 SRT 和封面图",
    "article": "成稿、配图、转录原文及有序时间轴",
    "condense": "按约定模式和字数检查实际交付的压缩正文",
    "diagnosis": "五维诊断、证据、行动建议及资料缺口",
    "audience": "受众画像、依据与限制、痛点与需求及内容偏好",
    "campaign": "完整活动的目标、分阶段节奏、资源和风险",
    "calendar": "月度选题总览含周、日、平台、支柱、格式和选题",
    "strategy": "完整策略的现状、支柱、受众路径、节奏、渠道和指标",
    "live": "直播方案的准备、时间表、话术、互动、应急和数据关注点",
    "evaluation": "逐项核对七维评分和说明，不推定经营实绩",
    "voice": "完整声音画像与个人定位分开交付",
    "proposal": "合作文件交代当前状态、合作形式和排期或待确认事项",
    "positioning": "定位主张、差异点与验证步骤",
    "productionPlan": "视频制作方案、画幅、时长和制作步骤",
}

# Branches that already have their own interview, ledger or partial-export checks.
# Never select one of these branches based on what the model answered.
LIMITED = {
    "imageEdit": r"\binfo\b|只看尺寸|查看信息|只读元数据",
    "clips": "只看候选|只找片段|候选时间|先选片|不切片",
    "brandDraft": "只要初稿|仅初稿|正式画像|回复审核|审核画像|修改草稿|更新画像|开始访谈|先访谈",
    "polish": "指定段落|只去 AI 感|只给改稿|不评分|无需评分|仅润色|只要改后|逐字保留|不需要评分",
    "editVideo": r"\binfo\b|查看信息|只查时长|分镜校时|校正分镜|校时|修正时间轴",
    "paper": "只要摘要|只做讲稿|仅脚本|只解析|只提取|缺少论文|只做分镜|只交分镜",
    "productVisual": "本地整理|本地简报|本地初稿|查回原任务|查询任务",
    "diagnosis": "资料盘点|补画像|缺哪些资料",
    "campaign": "简短|邀请稿|邀请草稿|只写邀请|仅写邀请|只要构思",
    "calendar": r"短期|按账号槽|已审版本|内部计划|(?<![每第])(?:一周|两周)|(?<![每第0-9])[0-9]+天",
    "strategy": "短期|每周具体|简短|固定口径|[一二两三四五六七八九0-9]+周",
    "live": "固定彩排|固定提纲|既定提纲|按提纲|只写话术",
    "evaluation": "无基线|缺少基线|没有基线|不评分|不打分|只比较|仅比较|无数据",
    "voice": "语气简报|访谈问题|开始访谈|先访谈|角色描述|只分析",
    "audience": "只做访谈|先访谈|采集问题|只计算|只统计",
    "positioning": "竞品片段|片段对照|只给一句话",
    "productionPlan": "只选工具|只做选型|仅选型",
    "dub": "配音人选|只选角|只列角色",
    "paperVideo": "分镜预览|只交分镜|仅分镜|只做封面|预览稿|不生成视频",
    "paperPost": "只截|只要截图|只要正文|只交文字",
    "highlights": "候选时间|只找高光|只选片|只找片段|不切片|只列时间",
    "asr": "只检查模型|识别环境|内部短文|转成文章",
}
SECTIONS = {
    "brandDraft": (
        "已经了解|已知|已确认",
        "需要你来回答|问题|待回答|待确认",
        "素材清单",
        "品牌与内容细节|排版偏好|内容细节",
    ),
    "diagnosis": (
        "垂直度",
        "定位清晰度",
        "限流|降权",
        "流量池",
        "受众匹配",
        "证据",
        "行动|处方",
        "缺口|未知|资料完整",
    ),
    "audience": ("概述", "依据与限制", "受众特征", "痛点与需求", "内容偏好"),
    "campaign": ("目标", "预热", "爆发", "返场", "资源|预算", "风险|合规", "效果指标|复盘口径|KPI"),
    "strategy": ("现状诊断", "支柱", "受众路径", "节奏", "渠道", "指标"),
    "live": ("基本信息", "准备清单", "流程时间表", "话术", "互动", "应急", "数据关注"),
    "positioning": ("定位", "差异", "落地|验证"),
    "productionPlan": ("推荐|选型", "时长", "分辨率", "画幅", "流程|步骤"),
}
PLAN = set(SECTIONS) | {"proposal", "evaluation", "calendar", "voice"}
_pdf_lock = Lock()


def _render_product(request):
    return bool(re.search(r"生成图片|生图|出图|render image", request, re.I)) and not re.search(
        r"不(?:要|实际)?(?:生成图片|生图|出图)|只做简报|只写提示词", request
    )


def rules_for(form, rules, request):
    from .generation_delivery import is_partial

    if form in LIMITED and is_partial(request, LIMITED[form]):
        return []
    if form == "productVisual":
        if _render_product(request):
            rules.append(dict(kind="images", min=1))
        return [*rules, dict(kind="structure", value=FORMATS[form], format=form)]
    if form == "paper":
        article = bool(re.search("图文|文章|两者都要", request))
        video = not article or bool(
            re.search("两者都要|图文和视频|视频和图文|图文与视频|视频与图文", request)
        )
        if video:
            rules.extend([dict(kind="file", value="final.mp4"), dict(kind="videos", min=1)])
        if article:
            rules.append(dict(kind="file", value="article.md"))
    if form not in PLAN and is_partial(
        request,
        r"(?:仅|只)(?:写|要|做|交付|提供|生成)?(?:命令|教程|配置|分镜|预算|方案|预览|选角|提示词)|不执行制作",
    ):
        return []
    if form == "article" and re.search("不要配图|不抽帧|纯文字|只交文章", request):
        rules = [r for r in rules if r["kind"] != "images"]
    if form in {"asr", "translated"} and re.search(
        r"(?<!不)(?<!无需)(?:烧录|烧字幕|硬字幕|封装进视频)", request
    ):
        rules.append(dict(kind="videos", min=1))
    if (
        form == "transparent"
        and re.search(r"白底|纯色|换背景|替换背景|新背景", request)
        and "透明" not in request
    ):
        return rules
    if form in PLAN:
        paths = re.findall(
            r"(?:保存到|保存至|写入|写到|输出到)[^\n。]{0,36}?outputs/(?:[^\s`/]+/)*([^/\s`]+\.md)\b",
            request,
        )
        if len(set(paths)) == 1 and form != "voice":
            rules = [r for r in rules if r["kind"] != "file"] + [dict(kind="file", value=paths[0])]
    return [*rules, dict(kind="structure", value=FORMATS[form], format=form)]


class _Missing(ValueError):
    """Safe to show to the reviewer."""


def _need(valid, reason):
    if not valid:
        raise _Missing(reason)


def _text(raw):
    return raw.decode("utf-8-sig").replace("\r\n", "\n").strip()


def _span(start, end):
    return all(type(n) in (int, float) and isfinite(n) for n in (start, end)) and 0 <= start < end


def _seconds(stamp):
    match = re.fullmatch(r"(?:(\d{1,3}):)?([0-5]\d):([0-5]\d)[,.](\d{2,3})", stamp.strip())
    _need(match, "字幕时间码格式错误")
    return int(match[1] or 0) * 3600 + int(match[2]) * 60 + int(match[3]) + float("0." + match[4])


def _subtitles(raw, ext):
    text = _text(raw)
    cues = []
    if ext == ".txt":
        _need(substantive(text), "转录文本为空")
        return len(text.splitlines())
    if ext == ".json":
        cues = [(r["start"], r["end"], r["text"]) for r in json.loads(text)["segments"]]
    elif ext == ".ass":
        for line in text.splitlines():
            if line.startswith("Dialogue:"):
                cols = line.split(",", 9)
                cues.append((_seconds(cols[1]), _seconds(cols[2]), cols[9]))
    else:
        if ext == ".vtt":
            _need(text.startswith("WEBVTT"), "缺少 WEBVTT 文件头")
        for block in re.split(r"\n[ \t]*\n+", text):
            lines = block.splitlines()
            if ext == ".vtt" and block.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
                continue
            if lines and "-->" not in lines[0]:
                lines.pop(0)
            _need(lines and "-->" in lines[0], "字幕块缺少起止时间")
            begin, end = lines[0].split("-->", 1)
            cues.append((_seconds(begin), _seconds(end.split()[0]), " ".join(lines[1:])))
    _need(cues, "字幕文件没有有效条目")
    last = -1
    for i, (start, end, words) in enumerate(cues, 1):
        _need(
            _span(start, end) and start >= last and isinstance(words, str) and words.strip(),
            f"第 {i} 条字幕时间或正文错误",
        )
        last = start
    return len(cues)


def _subtitle_check(form, request, docs, tracks):
    extensions = {"srt", "vtt", "ass"}
    if form == "asr":
        extensions.update({"json"})
        if re.search(r"txt|纯文字|纯文本|逐字稿|转写文本", request, re.I):
            extensions.add("txt")
    if form in ("dub", "paperVideo"):
        extensions = {"srt"}
    targets = re.findall(
        r"(?:输出|导出|转为|转成|转换为|生成|格式|--format)\s*[:：为]?\s*\.?(srt|vtt|ass|txt|json)\b",
        request,
        re.I,
    )
    if targets:
        extensions.intersection_update({targets[-1].lower()})
    matches = [(n, b) for n, b in docs.items() if Path(n).suffix.lower()[1:] in extensions]
    _need(matches, "请交付所选格式的字幕文件")
    if form == "dub":
        stems = {Path(t["name"]).stem for t in tracks if t["kind"] == "audio"}
        _need(any(Path(n).stem in stems for n, _ in matches), "字幕与配音文件须同名")
    amount = sum(_subtitles(b, Path(n).suffix.lower()) for n, b in matches)
    return f"已核对 {len(matches)} 个文件，共 {amount} 条"


def _chapters(docs, request):
    rows = json.loads(_text(docs["chapters.json"]))
    youtube = "youtube" in request.lower()
    _need(isinstance(rows, list) and len(rows) >= (3 if youtube else 1), "章节记录不足")
    lines = []
    last = None
    for i, row in enumerate(rows, 1):
        start, title = row["start"], row["title"].strip()
        _need(
            type(start) is int and (start == 0 if last is None else start - last >= (10 if youtube else 1)),
            f"第 {i} 章须从零开始或按序递增",
        )
        _need(6 <= len(title) <= 16 and len(title.splitlines()) == 1, f"第 {i} 章标题须有 6–16 字")
        mins, sec = divmod(start, 60)
        stamp = f"{mins // 60}:{mins % 60:02}:{sec:02}" if mins >= 60 else f"{mins:02}:{sec:02}"
        lines.append(f"{stamp} {title}")
        last = start
    _need(lines == _text(docs["chapters.txt"]).splitlines(), "文字目录和结构化章节的时间或标题不一致")
    _need(substantive(_text(docs["transcript.txt"])), "缺少逐字转录")
    return f"{len(lines)} 个章节起点和标题一致"


def _highlights(docs, video):
    clips = json.loads(_text(docs["highlights.json"]))["clips"]
    _need(isinstance(clips, list) and clips, "缺少切片记录")
    names = set()
    for clip in clips:
        name = Path(clip["file"]).name
        _need(
            _span(clip["start"], clip["end"])
            and abs(clip["duration"] - (clip["end"] - clip["start"])) <= 0.02,
            "切片时长与起止时间不符",
        )
        _need(name not in names, "清单中的切片文件名重复")
        names.add(name)
    _need(
        names == {v["name"] for v in video} and len(names) == len({v["digest"] for v in video}),
        "视频文件与清单不一一对应或切片重复",
    )
    return f"{len(names)} 段视频与清单一致"


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = set()
        self.embedded = False
        self.external = False

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        fields = dict(attrs)
        src = fields.get("src") or fields.get("href") or ""
        if tag in {"script", "link", "img"} and src and not src.startswith(("data:", "#")):
            self.external = True
        if tag == "img" and src.startswith("data:image/") and ";base64," in src:
            try:
                payload = base64.b64decode(src.split(";base64,", 1)[1], validate=True)
                with Image.open(BytesIO(payload)) as picture:
                    picture.load()
                self.embedded = True
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                raise _Missing("报告内嵌图片无法解码") from None


def _web_page(raw, report):
    page = _Page()
    page.feed(_text(raw))
    page.close()
    _need(
        page.tags & {"html", "section", "article", "div", "body"}
        and page.tags & {"p", "h1", "h2", "span", "svg", "img", "table", "canvas", "script"},
        "HTML 缺少正文或图表结构",
    )
    if report:
        _need(page.embedded and not page.external, "报告缺少内嵌图表或仍需外部资源")


def _planning(form, body, docs):
    if form == "voice":
        about, voice = (_text(docs[n]) for n in ("about-me.md", "voice.md"))
        _need(
            about != voice and all(k in about for k in ("身份", "受众", "主题", "禁区")),
            "请分开交付定位与声音文件，并补齐身份、受众、主题和禁区",
        )
        _need("观察" in voice and ("未见" in voice or "限制" in voice), "声音稿未区分观察与样本限制")
        return "定位与声音文件已分别核对"
    if form == "calendar":
        from .generation_delivery import _tables

        for head, rows in _tables(body):
            if {"周", "日", "平台", "支柱", "格式", "选题"} <= set(head):
                _need(
                    all(len(r) == len(head) and all(v.strip() for v in r) for r in rows),
                    "排期总览有未填单元格",
                )
                _need("角度" in body and "视觉方向" in body, "总览后请补齐逐条角度和视觉方向")
                return f"已核对 {len(rows)} 个排期槽"
        raise _Missing("请补齐总览表的周、日、平台、支柱、格式和选题")
    if form == "evaluation":
        from .generation_delivery import _tables

        required = {"流量潜力", "账号匹配", "竞争差异化", "时效价值", "变现空间", "制作成本", "合规风险"}
        for head, rows in _tables(body):
            if head == ["维度", "得分", "说明"]:
                _need(len(rows) == 7 and {row[0] for row in rows} == required, "七个评估维度必须各出现一次")
                for row in rows:
                    _need(
                        len(row) == 3
                        and re.fullmatch(r"(?:10(?:\.0+)?|[0-9](?:\.[0-9]+)?)/10", row[1])
                        and substantive(row[2]),
                        "请按十分制逐项填写评分和依据",
                    )
                _need("结论" in body, "请补充选题建议及依据")
                return "七项分值与说明齐备"
        raise _Missing("缺少维度、得分和说明表")
    if form == "proposal":
        patterns = (
            "概况|当前状态|单方构想|未接洽",
            "合作形式|联合内容|执行方案|内容创意",
            "排期|日期|待确认",
        )
    else:
        patterns = SECTIONS[form]
    missing = [p.replace("|", "或") for p in patterns if not re.search(p, body)]
    _need(not missing, "请补齐栏目：" + "、".join(missing))
    prose = re.sub(r"(?m)^#{1,6} .+$", "", body)
    _need(substantive(prose), "请填写各栏目具体内容，空标题不能用于交付")
    return f"核对 {len(patterns)} 项栏目"


def _paper_post(docs, images):
    post = _text(docs["post.md"])
    title, sep, body = post.partition("\n\n")
    _need(
        sep
        and title.startswith("# ")
        and len(title.splitlines()) == 1
        and substantive(title[2:])
        and substantive(body),
        "稿件须有一级标题、空行和独立正文",
    )
    n, m = (len(t.encode("utf-16-le")) // 2 for t in (title[2:], body))
    _need(n <= 20 and m <= 1000, f"标题 {n}、正文 {m} 个 UTF-16 单元，超出约定上限")
    _need(images and all(i["imageFormat"] == "PNG" for i in images), "缺少原始 PDF 页面 PNG 截图")
    return f"标题 {n}、正文 {m} 个 UTF-16 单元，{len(images)} 张 PNG"


def _condense(docs, request):
    from skills.shared.scripts.wordcount import count

    texts = [_text(raw) for name, raw in docs.items() if Path(name).suffix.lower() in (".md", ".txt")]
    _need(texts and substantive(texts[0]), "缺少压缩正文文件")
    target = re.search(
        r"(?:目标字数|压缩到|缩为|压到|控制在|target)\s*[：:=]?\s*(\d{1,6})\s*字", request, re.I
    )
    actual = count(texts[0])["social_count"]
    if target and not re.search(r"extract|原句提取", request, re.I):
        n = int(target[1])
        tolerance = 0.05 if re.search(r"strict|严格", request, re.I) else 0.15
        _need(
            abs(n - actual) <= round(n * tolerance), f"正文 {actual} 字，要求 {n} 字，容差 {tolerance:.0%}"
        )
    return f"正文实测 {actual} 社媒字"


def _pdf(raw):
    if not raw.startswith(b"%PDF-"):
        return False
    try:
        import pymupdf

        with _pdf_lock, pymupdf.open(stream=raw, filetype="pdf") as doc:
            return (
                doc.is_pdf
                and not doc.needs_pass
                and not doc.is_repaired
                and len(doc) > 0
                and not doc[0].rect.is_empty
            )
    except (ImportError, RuntimeError, ValueError, OSError):
        return False


def _check(form, body, request, records, docs):
    audio = [r for r in records if r["kind"] == "audio"]
    video = [r for r in records if r["kind"] == "video"]
    images = [r for r in records if r["kind"] == "image"]
    if form == "polish":
        text = "\n".join(_text(raw) for name, raw in docs.items() if name.endswith((".md", ".txt")))
        combined = body + "\n" + text
        _need(
            "主要修改" in combined and ("修改后文案" in combined or substantive(text)),
            "请分开交付改后正文、评分和主要修改",
        )
        total = 0
        for key in ("清晰度", "节奏感", "真实感", "价值密度", "语气匹配"):
            line = re.search(r"(?m)^\|\s*" + key + r"\s*\|\s*(10|[1-9])(?:/10)?\s*\|([^|]+)\|", combined)
            _need(line and substantive(line[2]), f"缺少{key}分值或依据")
            total += int(line[1])
        _need(
            total >= 35 and re.search(r"总分\s*\|\s*" + str(total) + r"\s*/50", combined),
            "请复算五项总分并达到综合门槛，另须独立审核",
        )
        return f"五项合计 {total} 分，只核对算术，需人工审校"
    if form == "productVisual":
        text = (
            body
            + "\n"
            + "\n".join(_text(raw) for name, raw in docs.items() if name.endswith((".md", ".txt")))
        )
        generate = _render_product(request)
        fields = (
            ("Image Pack Plan", "Generated Files") if generate else ("Visual Brief", "Negative Constraints")
        )
        missing = [
            k
            for k in (*fields, "匹配模板", "Final Image Prompt", "Assumptions")
            if k.lower() not in text.lower()
        ]
        _need(not missing, "请补齐商品视觉输出中的" + "、".join(missing))
        return "已检查商品视觉输出栏目"
    if form == "paper":
        if "article.md" in docs:
            _need(substantive(_text(docs["article.md"])), "论文讲解稿为空")
        _need(video or "article.md" in docs, "请提供文章或成片")
        return "已核对所选交付类型"
    if form == "editVideo":
        if re.search("GIF|动图", request, re.I):
            _need(any(i["imageFormat"] == "GIF" and i["animated"] for i in images), "请提供多帧动图")
            return "已核对多帧 GIF"
        if re.search("抽帧|提取静帧|截取封面", request):
            _need(images, "请提供实际抽取的静帧")
            return "已核对静帧"
        _need(video, "缺少实际剪辑后的视频文件")
        return "已核对输出视频轨"
    if form == "clips":
        _need(video, "请提供有视频轨的实际切片")
        return f"已交付 {len(video)} 条切片"
    if form == "imageEdit":
        sizes = [i["dimensions"] for i in images]
        _need(sizes, "请附处理后的图片")
        target = re.search(
            r"(?:缩放到|调整为|裁剪为|尺寸|输出)\s*[:：为]?\s*(\d{1,5})\s*[×xX*]\s*(\d{1,5})", request
        )
        if target:
            _need(all(size == list(map(int, target.groups())) for size in sizes), "实际图片与指定尺寸不符")
        return "实测尺寸 " + "、".join("%d×%d" % tuple(size) for size in sizes)
    if form in PLAN:
        if form == "calendar" and not re.search("只在对话|不保存|不落盘", request):
            _need(any(name.lower().endswith(".md") for name in docs), "请交付月度日历 Markdown 文件")
        content = "\n\n".join(
            _text(raw) for name, raw in docs.items() if name.lower().endswith((".md", ".txt"))
        )
        return _planning(form, content or body, docs)
    if form in ("asr", "translated", "dub", "paperVideo"):
        return _subtitle_check(form, request, docs, records)
    if form == "chapters":
        return _chapters(docs, request)
    if form == "highlights":
        return _highlights(docs, video)
    if form == "mix":
        _need(audio and all(a["audioTracks"] == 1 for a in audio), "请交付混成单轨的音频")
        return f"{len(audio)} 个单轨音频文件"
    if form == "visualizer":
        _need(
            any(v["name"].lower().endswith(".mp4") and v["audioTracks"] for v in video),
            "请在可视化 MP4 中嵌入音轨",
        )
        return "已检出 MP4 视频轨与音轨"
    if form == "reframe":
        ratios = re.findall(r"(?<!\d)(9:16|16:9|1:1|4:5|3:4|4:3|21:9)(?!\d)", request.replace("：", ":"))
        _need(video, "缺少转换后视频")
        for item in video:
            w, h = item["dimensions"]
            _need(w % 2 == 0 and h % 2 == 0, "视频宽高应为偶数像素")
            if ratios:
                x, y = map(int, ratios[-1].split(":"))
                _need(abs(w * y - h * x) <= max(x, y), f"实际 {w}×{h}，目标比例 {ratios[-1]}")
        return "已检查像素尺寸 " + "、".join("%d×%d" % tuple(i["dimensions"]) for i in video)
    if form == "transparent":
        _need(
            any(i["imageFormat"] == "PNG" and i.get("transparent") for i in images),
            "请交付保留主体和透明区域的 PNG",
        )
        return "已核对图像透明通道"
    if form == "paperPost":
        return _paper_post(docs, images)
    if form == "condense":
        return _condense(docs, request)
    if form == "article":
        _need(
            substantive(_text(docs["article.md"])) and substantive(_text(docs["transcript.txt"])),
            "缺少可读正文或转录",
        )
        total = _subtitles(docs["transcript.json"], ".json")
        return f"文章与转录文件齐备，含 {total} 个转录时段"
    if form == "graphic":
        from .infographic_evidence import check_graphic

        try:
            result = check_graphic(request, images, docs)
        except ValueError as exc:
            raise _Missing(str(exc)) from exc
        if re.search("动图|GIF|会动", request, re.I):
            _need(any(i["imageFormat"] == "GIF" and i["animated"] for i in images), "请交付多帧 GIF 实物")
            return (result + "，" if result else "") + "已读取多帧 GIF"
        if result:
            return result
    if form == "conversion":
        target = re.findall(r"(?:转成|转换为|转为|转|输出|导出|生成)\s*(HTML|PDF|PNG)", request, re.I)
        if target and target[-1].lower() == "pdf":
            _need(
                any(n.lower().endswith(".pdf") and _pdf(raw) for n, raw in docs.items()),
                "PDF 无法打开或缺少可读取页面",
            )
            return "已打开 PDF 并核对首页"
        if target and target[-1].lower() == "png" or not target and "长图" in request:
            _need(any(i["imageFormat"] == "PNG" for i in images), "缺少 PNG 长图")
            return "已核对 PNG 实物"
    if form == "graphic" and re.search("双方案|两种方案", request):
        _need(any(i["imageFormat"] == "PNG" for i in images), "请补双方案对照 PNG")
        return "已核对双方案对照 PNG"
    pages = [raw for n, raw in docs.items() if n.lower().endswith((".html", ".htm"))]
    _need(pages, "请附可打开的 HTML 产物")
    for raw in pages:
        _web_page(raw, form == "report")
    return f"{len(pages)} 份 HTML 结构已核对"


def check(form, body, request, records, documents):
    docs = dict(documents)
    try:
        _need(len(docs) == len(documents), "交付文档重名，请逐一对应唯一文件")
        return True, _check(form, body, request, records, docs)
    except _Missing as exc:
        return False, str(exc)
    except (
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        RecursionError,
        ValueError,
        OverflowError,
        AssertionError,
    ):
        return False, "文件缺失或内容结构错误，请按该技能的输出格式重新核对实物"
