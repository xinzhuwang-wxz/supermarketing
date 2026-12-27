"""Frozen staged-delivery and report checks, separate from channel authorization."""

import csv
import json
import re
from urllib.parse import urlsplit
from pathlib import Path

from .generation_evidence import substantive
from .generation_formats import _need, _Missing, _text

STAGES = {
    "design": "成品卡片实图",
    "chart": "本地 PNG 和对应数据表，或明确指定的远程托管链接",
    "wechatLayout": "干净正文与对应的可复制预览",
    "novel": "本阶段设定、大纲或指定章节",
    "series": "剧集设定、剧本、分镜或成片",
    "pipeline": "成片、设计表、质量门和交付清单",
    "voiceOutput": "获准合成后的实际音频",
}
REPORTS = {
    "record": "正式记录卡的编号、版本和四段内容",
    "roi": "指标、投入与计算口径",
    "comments": "评论样本总数与分类计数",
    "postmortem": "内容复盘的结论、依据与待验证假设",
    "postScore": "五维编辑评分与合计",
    "analytics": "发布分析数据摘要、结果、方法与局限",
    "monthly": "月度复盘的数据质量、表现和建议",
    "advice": "策略诊断、优先建议与执行步骤",
    "algorithm": "算法变化、影响、建议及来源",
    "competitors": "竞品样本、分布、差异与行动",
    "gap": "需求信号、竞品覆盖与验证依据",
    "platforms": "平台观察、可比性与适配建议",
    "events": "日期区间、节点及时间依据",
    "news": "资讯来源、要闻与选题方向",
    "rss": "订阅摘要与来源链接",
    "trends": "热榜查询范围、原文或缺口说明",
    "ugc": "检索范围、发现与互动建议",
    "persona": "人设维度、分数与偏离依据",
    "checklist": "逐项检查结论与阻塞项合计",
    "quality": "合规、质量分维度说明与整改项",
    "risk": "风险等级与逐项风险依据",
    "search": "关键词位置、搜索信号与改进建议",
    "community": "评论处理、反哺选题或危机分级方案",
}
TEMPLATES = {
    "postmortem": ("结论|复盘|核算", "依据|样本|观察|基线", "验证|假设|建议|下一步|改进"),
    "analytics": ("数据摘要", "分析结果", "关键发现", "方法论", "局限性"),
    "monthly": ("数据来源|数据质量", "月度概览|月度总结", "表现|最佳|最差", "内容支柱|格式", "下月|下一步"),
    "advice": ("现状诊断|当前表现", "策略建议|优先", "执行|验证|下一步"),
    "algorithm": ("更新|观察", "影响", "来源|原文", "建议|待核"),
    "competitors": ("竞品|对标", "选题|内容", "格式|节奏|观察", "差异|机会|行动"),
    "gap": ("选题", "需求|信号", "竞品|覆盖", "验证|证据"),
    "platforms": ("平台|原始数据", "差异|可比性|对照", "建议|下次核对|适配"),
    "events": ("时间范围|日期依据", "节点|事件", "日期|时间"),
    "news": ("日期|时间|窗口", "来源|信息源", "要闻|资讯", "方向|选题"),
    "ugc": ("关键词|检索词", "平台", "发现|反馈", "建议|互动"),
    "risk": ("低风险|中风险|高风险|风险等级", "来源|授权|原创|版权", "建议|风险清单|处置"),
    "search": ("关键词|搜索场景", "命中|位置|出现", "建议|修改|优化"),
}
# Existing alternate paths whose artifacts are owned by a dedicated exporter.
PARTIAL = {
    "design": r"只做参考|只选配色|只选风格|只给风格建议|仅审计|仅质检",
    "wechatLayout": r"选主题|主题库|主题预览|自定义主题|新主题|只校验|仅校验",
    "pipeline": r"查状态|查询进度|待审批|待确认|设计表草案|环境自检|仅预览|先预览|只做分场|只转录|待作答|批准前",
    "voiceOutput": r"仅登记|只注册|只检查授权|仅克隆|只克隆|音色列表|只查|仅本机克隆|离线克隆|只上传",
    "novel": r"检查设定|进度|角色讨论|只想构思|只聊",
    "series": r"只写梗概|只选角|只估预算|只改对白|只做预览",
    "record": r"虚构|访谈|草稿|演练|只列|列出|查找",
    "postScore": r"只存意见|自定义维度|三项|指定维度|不评分",
    "analytics": r"简短比较|只比较|仅对照|只核算",
    "monthly": r"只比较|仅比较|简短比较|只算",
    "news": r"只查|快速浏览|只列来源",
    "rss": r"管理订阅|添加订阅|取消订阅|仅列出|只看源",
    "persona": r"没有画像|缺少画像|临时规范|只看|只核对",
    "quality": r"仅核对证据|仅查证据|只检查证据",
    "community": r"只回一条|只写一句",
}


def _remote_chart(request):
    return bool(re.search("远程托管|托管URL|托管链接|远程图表|AntV API", request, re.I)) and not re.search(
        "仅本地|只用本地|不联网|禁止上传", request
    )


def rules_for(form, rules, request):
    from .generation_capabilities import PREP
    from .generation_delivery import is_partial

    if is_partial(request, PREP):
        return []
    if is_partial(request, PARTIAL.get(form, r"(?!)")):
        return []
    if form in STAGES and is_partial(
        request, r"只(?:做|给|写|交付|要)(?:方案|计划|命令|步骤|分镜预览)|不制作|不执行|暂不生成"
    ):
        return []
    if form == "chart" and not _remote_chart(request):
        rules.append(dict(kind="images", min=1))
    if form == "design" and not re.search(r"渲染|出图|成品|生成卡片|制作卡片|交付实图", request):
        return []
    if form == "voiceOutput" and not re.search(r"合成|配音|朗读|旁白|成品|生成口播|生成音频", request):
        return []
    if form == "novel":
        if "立项" in request:
            rules.extend(
                dict(kind="file", value=n + ".md") for n in ("world", "characters", "voice", "canon")
            )
        elif "大纲" in request:
            rules.extend(dict(kind="file", value=n + ".md") for n in ("overview", "volumes", "chapters"))
        elif match := re.search(r"第\s*([1-9]\d{0,4})\s*章", request):
            rules.append(dict(kind="file", value=f"{int(match[1]):03}.md"))
    if form == "series":
        if "剧集圣经" in request or "立项" in request:
            rules.append(dict(kind="file", value="series-bible.md"))
        elif "分镜" in request and "成片" not in request:
            rules.append(dict(kind="file", value="shots.json"))
        elif re.search("剧本|写脚本", request) and "成片" not in request:
            rules.append(dict(kind="file", value="script.md"))
        else:
            rules.extend([dict(kind="videos", min=1), dict(kind="file", value="final.mp4")])
    if form in REPORTS and re.search("只在对话|不保存|无需文件|不落盘", request):
        rules = [r for r in rules if r["kind"] != "file"]
    return [*rules, dict(kind="structure", value=(STAGES | REPORTS)[form], format=form)]


def _pipeline(docs, records):
    manifest = json.loads(docs["manifest.json"])
    report = json.loads(docs["gate-report.json"])
    gates, summary = report["gates"], report["summary"]
    _need(
        isinstance(gates, list)
        and gates
        and len(gates) == summary["total"] == summary["pass"]
        and summary["fail"] == 0
        and len({g["id"] for g in gates}) == len(gates)
        and {"verify", "render"} <= {g["phase"] for g in gates}
        and all(g["status"] == "PASS" and type(g["exit"]) is int and g["exit"] == 0 for g in gates),
        "请核对验证和渲染两阶段的原始质量门、退出状态与合计",
    )
    _need(manifest["run_id"] and manifest["stages"]["deliver"] == "done", "缺少原运行的交付阶段记录")
    for name in ("final.mp4", "design-table.md", "gate-report.json"):
        raw = [r for r in records if r["name"] == name]
        linked = [r for r in manifest["files"] if r["name"] == name]
        _need(
            len(raw) == len(linked) == 1
            and raw[0]["size"] == linked[0]["bytes"]
            and raw[0]["digest"][:16] == linked[0]["sha256"],
            f"请核对清单中 {name} 的大小与摘要",
        )
    return f"两阶段共 {len(gates)} 项，文件摘要一致。人工批准仍以原产线为准"


def _staged(form, body, request, records, docs):
    if form == "pipeline":
        return _pipeline(docs, records)
    if form == "wechatLayout":
        pages = [_text(v) for n, v in docs.items() if n.endswith(".html")]
        clean = [
            p
            for p in pages
            if re.fullmatch(r"(?is)<section\b.*</section>", p) and not re.search(r"(?i)<script\b", p)
        ]
        previews = [p for p in pages if "复制" in p and "<button" in p and "<script" in p]

        def strip_src(page):
            return re.sub(r'(?i)src=["\x27][^"\x27]*["\x27]', "src", page)

        _need(
            len(clean) == len(previews) == 1 and strip_src(clean[0]) in strip_src(previews[0]),
            "请附同一正文的干净 HTML 与复制预览页",
        )
        return "复制区与正文结构相符，内联图片另核"
    if form == "novel":
        markdown = [
            n
            for n, raw in docs.items()
            if n.endswith(".md") and substantive(re.sub(r"(?m)^#.*$", "", _text(raw)))
        ]
        if "立项" in request:
            _need(
                {"world.md", "characters.md", "voice.md", "canon.md"} <= set(markdown),
                "请填写项目设定内容，不能只交标题",
            )
        elif "大纲" in request:
            _need(
                {"overview.md", "volumes.md", "chapters.md"} <= set(markdown),
                "三级大纲须分别保存并填写内容",
            )
        elif match := re.search(r"第\s*([1-9]\d{0,4})\s*章", request):
            _need(f"{int(match[1]):03}.md" in markdown, "指定章节缺少实质正文")
        else:
            _need(any(re.fullmatch(r"\d{3,}\.md", n) for n in markdown), "缺少按章节编号保存的正文")
        _need(markdown, "请填写相应设定、大纲或章节正文")
        return f"核对 {len(markdown)} 份项目文稿"
    if form == "series":
        if "shots.json" in docs:
            data = json.loads(docs["shots.json"])
            shots = data.get("shots") if isinstance(data, dict) else data
            _need(
                isinstance(shots, list) and shots and all(isinstance(s, dict) and s for s in shots),
                "分镜记录为空或不完整",
            )
        _need(
            any(r["name"] in ("series-bible.md", "script.md", "shots.json", "final.mp4") for r in records),
            "缺少相应剧集产物",
        )
        return "已核对本轮剧集文件，逐镜授权和进度请查项目记录"
    if form == "chart":
        if not _remote_chart(request):
            charts = [
                r
                for r in records
                if r["kind"] == "image" and r.get("imageFormat") == "PNG" and r["dimensions"] == [960, 560]
            ]
            _need(charts, "缺少本地图表 960×560 PNG")
            for item in charts:
                page = _text(docs[Path(item["name"]).with_suffix(".html").name])
                _need(
                    '<svg id="chart"' in page and "<table" in page and "<td" in page,
                    "请提供同名含数值表的 HTML",
                )
            return f"已核对 {len(charts)} 张本机 PNG 与同名数据表，数值和单位另审"
        links = re.findall(r"!\[[^\]]*\]\((https://[^\s)]+)\)", body)
        valid = [
            u
            for u in map(urlsplit, links)
            if u.hostname and "." in u.hostname and not u.username and not u.password
        ]
        _need(valid, "请提供原制图请求返回的 HTTPS 图片链接")
        return "只核对链接格式，须打开原图复核来源、单位和可读性"
    if form == "design":
        sizes = [r["dimensions"] for r in records if r["kind"] == "image"]
        _need(sizes, "请交付实际渲染的卡片图片")
        return f"实际解码 {len(sizes)} 张卡片"
    _need(any(r["kind"] == "audio" for r in records), "请交付已授权合成的原音频，登记记录不能代替音轨")
    return "已核对音频轨，授权与登记须查原业务记录"


def _json_report(body, docs):
    raw = [data for n, data in docs.items() if n.endswith(".json")]
    if len(raw) == 1:
        return json.loads(raw[0])
    block = re.search(r"```(?:json)?\s*(\{[\s\S]+?\})\s*```", body)
    return json.loads(block[1] if block else body)


_SCORES = ("✅", "⚠️", "❌")
_VERDICTS = ("✅ 可发布", "⚠️ 需修改", "❌ 不达标")
_RISKS = ("low", "medium", "high")


def _quality(data):
    """Check the consistency of the report, never authorize publication."""
    compliance, quality = data["compliance"], data["quality"]
    risk, score, overall = compliance["risk_level"], quality["score"], data["overall_verdict"]
    _need(
        risk in _RISKS and score in _SCORES and overall in _VERDICTS,
        "请按当前技能约定填写风险等级、质量评分和三级结论",
    )
    issues = compliance["issues"]
    _need(isinstance(issues, list), "合规问题须逐项记录")
    for issue in issues:
        _need(
            issue.get("severity") in _RISKS
            and all(substantive(issue.get(k)) for k in ("reason", "suggestion")),
            "每条合规问题须有有效风险等级、理由和建议",
        )
        _need(_RISKS.index(issue["severity"]) <= _RISKS.index(risk), "合规等级低于已记录问题的严重程度")
    if (
        data.get("manualVerificationRequired")
        or compliance.get("manualVerificationRequired")
        or any(i.get("manualVerificationRequired") or i.get("type") == "疗效声明待核实" for i in issues)
    ):
        _need(risk != "low" and issues, "待人工核实的声明须列入合规问题并至少标中风险")
    dims = quality["dimensions"]
    _need(
        isinstance(dims, list)
        and dims
        and all(
            substantive(d.get("name")) and substantive(d.get("note")) and d.get("score") in _SCORES
            for d in dims
        ),
        "每个质量维度须有名称、说明及 ✅、⚠️ 或 ❌ 之一",
    )
    _need(len({d["name"].strip() for d in dims}) == len(dims), "质量维度不得重复计入")
    _need(not any(d["score"] == "❌" for d in dims) or score == "❌", "存在需返工的维度，质量结论不一致")
    expected = _VERDICTS[max(_RISKS.index(risk), _SCORES.index(score))]
    _need(overall == expected, f"合规与质量结论不一致，本报告应为 {expected}")
    return f"核对 {len(issues)} 个合规问题和 {len(dims)} 个维度。报告结论为 {overall}，不授予发布权限"


def _audit(form, data):
    if form == "persona":
        dimensions = data["dimensions"]
        _need(
            data["verdict"] in ("consistent", "minor_drift", "major_drift")
            and substantive(data["summary"]),
            "缺少偏离判定或总结",
        )
        _need(dimensions and len({d["dimension"] for d in dimensions}) == len(dimensions), "维度缺失或重复")
        for row in dimensions:
            _need(
                substantive(row["dimension"])
                and substantive(row["evidence"])
                and row["status"] in ("aligned", "drifted"),
                "请为每个维度提供原稿证据和状态",
            )
        scores = [data["overall_score"], *(d["score"] for d in dimensions)]
        _need(all(type(n) in (int, float) and 0 <= n <= 100 for n in scores), "分值须在 0–100 之间")
        _need(
            not any("定位与内容赛道" in d["dimension"] and d["score"] < 40 for d in dimensions)
            or scores[0] <= 59
            and data["verdict"] == "major_drift",
            "赛道定位低于 40 时总分与偏离结论不符",
        )
        return f"{len(dimensions)} 个维度附有证据，结论交独立复核"
    if form == "quality":
        return _quality(data)
    if form == "comments":
        n = data["total"]
        _need(type(n) is int and n >= 0, "请核对样本数")
        if "sentiment" in data:
            freq = data["sentiment"]["distribution"]
            _need(
                freq and all(type(v) is int and v >= 0 for v in freq.values()) and sum(freq.values()) == n,
                "情感分布与评论总数不一致",
            )
            for k in ("demands", "questions", "complaints"):
                _need(type(data[k]["count"]) is int and 0 <= data[k]["count"] <= n, "分类数量超出样本范围")
        else:
            _need(
                len(data["comments"]) == n
                and data["observation_window"]["start"]
                and data["observation_window"]["end"]
                and data["likes"]["known_count"] + data["likes"]["missing_count"] == n,
                "固定观察窗、有效评论数或点赞缺值数不一致",
            )
        return f"已复算 {n} 条评论的分类记录"
    rows = data["checklist"]
    _need(
        rows
        and all(
            substantive(i["item"]) and i["status"] in ("pass", "fail", "warn") and substantive(i["detail"])
            for i in rows
        ),
        "请补齐清单项目、结果和依据",
    )
    passed = sum(r["status"] == "pass" for r in rows)
    failed = any(r["status"] == "fail" for r in rows)
    _need(
        data["score"] == f"{passed}/{len(rows)}"
        and bool(data["blocking_issues"]) == failed
        and data["status"] == ("not_ready" if failed else "ready"),
        "总计或阻塞结论与明细不一致",
    )
    return f"核对 {len(rows)} 项检查记录，未授予提交权限"


def _report(form, text, request, docs):
    if form == "checklist" and "本次检查通过" in text:
        total = re.search(r"本次检查通过\s*(\d+)\s*项，共\s*(\d+)\s*项", text)
        sections = re.split(r"(?m)^## (阻塞|待核验|建议|通过)\s*$", text)
        rows = [
            status
            for status, block in zip(sections[1::2], sections[2::2])
            for _ in re.findall(r"(?m)^- \*\*.+?\*\*：\S.+", block)
        ]
        _need(
            total and rows and rows.count("通过") == int(total[1]) and len(rows) == int(total[2]),
            "发布清单逐行统计与合计不一致",
        )
        return f"已核对 {len(rows)} 条清单明细，实际发布仍需授权"
    if form in ("quality", "checklist", "persona", "comments"):
        return _audit(form, _json_report(text, docs))
    if form == "record":
        _need(any(re.fullmatch(r"card-[0-9]{3,}\.md", n) for n in docs), "未找到已编号的正式记录卡")
        versions = re.split(r"(?m)^## v\d+ · \d{4}-\d\d-\d\d", text)
        _need(len(versions) > 1, "记录卡缺少版本和日期")
        for title in ("核心要点", "机理", "具体方法", "使用范围·适用", "使用范围·不适用"):
            _need(re.search(r"(?m)^### " + title + r"\s+[^#\s].+", versions[-1]), "请填写本版" + title)
        return "本版核心、机理、方法和适用边界齐备"
    if form == "roi":
        tables = [b for n, b in docs.items() if n.lower().endswith(".csv")]
        if tables or re.search("CSV|可编辑|重算公式", request, re.I):
            _need(tables, "缺少实际导出的指标表")
            for raw in tables:
                rows = list(csv.reader(_text(raw).splitlines()))
                _need(
                    len(rows) > 1
                    and all(len(r) == len(rows[0]) for r in rows[1:])
                    and "ROI" in str(rows[0]),
                    "请核对 CSV 表头与活动数据列",
                )
                if "公式" in request:
                    _need(
                        all(any(cell.startswith("=") for cell in r) for r in rows[1:]),
                        "请为活动数据保留可重算公式",
                    )
            return "已核对实际指标表和列数，分母与原始投入另审"
        _need(
            re.search("CTR|CPC|ROAS|ROI", text, re.I)
            and re.search("花费|投入|费用|公式|分母|数据不足", text),
            "请提供指标与投入或缺失的分母",
        )
        return "指标与投入说明齐备，原始数值另审"
    if form == "postScore":
        scores = []
        for key in ("钩子强度", "声音匹配度", "价值密度", "结构与格式", "发布就绪度"):
            match = re.search(key + r"[^\n\d]*(10|[0-9])/10", text)
            _need(match, "缺少评分项 " + key)
            scores.append(int(match[1]))
        _need(
            re.search(r"总分\s*" + str(sum(scores)) + r"/50", text) and "建议" in text,
            "请复算五维合计并给出可核对的改进建议",
        )
        return f"合计 {sum(scores)} 分，仅核对算术"
    if form == "community":
        if re.search("危机|舆情", request):
            patterns = ("分级|级别", "声明", "红线|禁止", "时效|时间")
        elif "选题" in request:
            _need(
                3 <= len(re.findall(r"(?m)^\s*(?:#{1,4} )?\d+[.、)]\s*\S+", text)) <= 5,
                "请按编号逐条列出 3–5 条选题",
            )
            return "已核对选题条数，未执行回复"
        else:
            patterns = ("回复|回应", "分级|分层|分类", "处理|升级")
    elif form in ("trends", "rss"):
        zero = re.search(r"(?<!\d)(?:零|0)\s*条|无结果|未找到|未获取", text)
        _need(re.search(r"\d{1,2}[-月/]\d{1,2}|日期|查询时间", text), "缺少实际查询日期")
        _need(
            re.search(r"https?://[^\s)]+", text) or zero and re.search("缺少|原因|失败|待核实|无法", text),
            "有结果需注明原链，零结果请说明证据缺口",
        )
        return "已核对查询范围与来源或缺口，未访问链接"
    else:
        patterns = TEMPLATES[form]
    missing = [p.replace("|", "或") for p in patterns if not re.search(p, text)]
    _need(not missing, "请补齐本模式中的" + "、".join(missing))
    _need(substantive(re.sub(r"(?m)^#{1,6} .*", "", text)), "只有标题，缺少实际分析依据")
    return f"核对 {len(patterns)} 项报告栏目，数据与结论仍需独立复核"


def check(form, body, request, records, documents):
    try:
        docs = dict(documents)
        _need(len(docs) == len(documents), "同名交付文件无法唯一匹配，请核对原件")
        if form in STAGES:
            return True, _staged(form, body, request, records, docs)
        if form in ("analytics", "monthly") or re.search("保存报告|保存为 Markdown", request, re.I):
            _need(any(n.lower().endswith(".md") for n in docs), "缺少实际保存的 Markdown 报告")
        text = (
            "\n\n".join(_text(raw) for n, raw in docs.items() if n.lower().endswith((".md", ".txt")))
            or body
        )
        return True, _report(form, text, request, docs)
    except _Missing as exc:
        return False, str(exc)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError, csv.Error):
        return False, "报告缺少声明字段、有效文件或对应记录，请按当前技能的交付格式复核"
