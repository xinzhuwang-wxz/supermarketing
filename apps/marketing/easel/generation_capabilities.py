"""Public skill capabilities and the applicable stage of a frozen task.

A capability describes what can be checked. It contains no operator data and
is never a receipt, a verification result or permission to execute an action.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1] / "skills"

# These operations already have authoritative stores. Requiring an article or
# grading their chat response would not establish the outcome of any of them.
OPERATIONS = {
    "asset-manager": ("素材清单与归档结果", "内容库", "实际文件、引用关系与归档位置"),
    "batch-process": ("批处理结果", "批处理任务", "输入清单、逐项输出与失败数"),
    "skill-my-account": ("本机账号状态", "经营账号目录", "目标平台、绑定代次和授权状态"),
    "skill-profile-builder": ("画像草稿与六份档案", "画像库", "来源确认、目标画像和保存回读"),
    "skill-profile-manager": ("画像版本及变更记录", "画像库", "指定画像、修订与实际变更"),
    "template-library": ("模板保存或复用结果", "模板库", "模板标识、版本与实际文件"),
    "skill-content-calendar-log": ("日历记录", "排期日历", "账号、日期、原条目及状态"),
    "skill-data-tracker": ("数据快照或趋势记录", "账号数据台账", "所属账号、统计窗口和去重口径"),
    "skill-publish-log": ("发布记录或统计", "发布日志", "原作品、时间与记录版本"),
    "skill-xhs-analyzer": ("已授权的笔记样本分析", "已有材料与导出记录", "采样范围、统计区间和逐项来源"),
    "skill-cross-platform-publish": ("逐平台交接计划及回执", "发布中心", "按平台核对原请求、绑定和渠道结果"),
    "skill-publish-notify": ("通知回执", "通知任务", "目标渠道、原请求与确认回执"),
    "skill-publish-scheduler": ("排期结果", "排期日历", "条目、时区及执行回执分开核对"),
    "skill-short-link": ("短链或追踪地址", "链接记录", "原链接、参数、服务回执与落点"),
    "skill-xhs-comment-reply": ("评论拟答与审核记录", "评论任务", "原评论、拟答版本与人工操作记录"),
}
PUBLICATION = {
    "skill-bilibili-upload": "bilibili",
    "skill-channels-upload": "channels",
    "skill-douyin-upload": "douyin",
    "skill-kuaishou-upload": "kuaishou",
    "skill-toutiao-publisher": "toutiao",
    "skill-wechat-publisher": "wechat-oa",
    "skill-xhs-publisher": "xiaohongshu",
    "skill-zhihu-answer": "zhihu",
    "skill-zhihu-publisher": "zhihu",
}
for _name in PUBLICATION:
    OPERATIONS[_name] = (
        "平台草稿或递交记录",
        "发布中心",
        "核对原账号、绑定代次和操作编号，草稿、受理与发表分别确认",
    )

OPERATIONS["skill-douyin-upload"] = (
    "抖音预演记录与人工交接包", "人工交付", "核对原账号、版本和交接文件，实发结果另行回填"
)
OPERATIONS["skill-wechat-publisher"] = (
    "公众号交接包或已授权的存稿回执", "稿件工作室", "核对标题、摘要、正文、封面、图位和原稿编号"
)

STAGED = {
    "card-design": ("卡片设计或已渲染的实图", "卡片制作与视觉审阅", "实图、可读性和裁切"),
    "chart-visualization": (
        "本地 PNG 与数据表或远程托管链接",
        "原制图请求与审图人",
        "原图、数据、来源、单位及实际可读性",
    ),
    "gzh-design": ("干净正文 HTML 和复制预览", "本机排版校验与编辑", "正文结构、复制区与预览配对"),
    "novel-writer": ("设定、大纲或章节稿", "小说项目的原版本与编辑", "按本轮阶段核对章节文件和编号"),
    "short-drama": ("剧本、分镜或单集成片", "短剧项目与本集审片人", "逐集核对当次文件、音轨和视频"),
    "video-production": (
        "成片与质量门报告",
        "视频产线的原运行记录与人工验收",
        "视频轨、逐项质量门与交付清单",
    ),
    "voice-clone": ("音色登记记录或合成语音", "音色授权与供应方原任务", "登记与合成分开，成品须有音轨"),
}

LAYERS = {
    "produce": "成品",
    "plan": "策划",
    "publish": "平台交付",
    "discover": "发现报告",
    "attribute": "归因报告",
    "general": "工作资料",
}
PREP = re.compile(
    r"配置帮助|使用说明|如何使用|怎么用|只(?:想|要|需)?(?:了解|解释|咨询|查看帮助|准备|预检)|缺少账号|没有账号|暂无账号|等待(?:人工)?(?:确认|授权|审批)|先不执行|不要执行|未授权|不发起"
)
DRAFT = re.compile(
    r"只(?:做|写|交|要|生成|保存)?(?:待审稿|文案|稿件|草稿|回复稿|方案|简报)|仅草拟|不发布|不外发|不上传|禁止发布|不递交"
)
LOOKUP = re.compile(
    r"查回|查原|原请求|原操作|回执|查状态|查询状态|核对结果|操作编号|operation[_ ]?id", re.I
)


def stage_for(name, mode, request, primary, declared):
    if not primary:
        return "参考方法"
    from .generation_delivery import is_partial

    if is_partial(request, PREP):
        return "准备说明"
    if mode == "operations":
        if LOOKUP.search(request):
            return "原操作回查"
        if is_partial(request, DRAFT):
            return "草稿准备"
        return "原业务核对"
    if name == "voice-clone" and not declared:
        return "音色授权与登记"
    if not declared:
        return "准备或局部任务"
    return "报告交付" if mode == "report" else "成品交付"


def describe(name, layer, declaration):
    if name in OPERATIONS:
        output, authority, check = OPERATIONS[name]
        mode = "operations"
        checks = [check]
        stages = ["准备说明", "草稿准备", "原业务核对", "原操作回查"]
    elif name in STAGED:
        output, authority, check = STAGED[name]
        mode = "staged"
        checks = [check]
        stages = ["准备说明", "准备或局部任务", "成品交付"]
        if name == "voice-clone":
            stages.insert(1, "音色授权与登记")
    else:
        try:
            spec = json.loads(declaration)
        except (ValueError, TypeError, RecursionError):
            return None
        if not isinstance(spec, dict) or not isinstance(spec.get("requirements"), list):
            return None
        from .generation_delivery import FORMATS
        from .generation_formats import FORMATS as FILES
        from .generation_reports import REPORTS

        form = spec.get("format")
        if not isinstance(form, str):
            return None
        mode = "report" if form in REPORTS else "delivery"
        output = (
            REPORTS.get(form)
            or FILES.get(form)
            or FORMATS.get(form)
            or {
                "images": "可解码的图片",
                "audio": "音频文件",
                "videos": "视频成品",
                "note": "成套图文和元数据",
            }.get(form, LAYERS.get(layer, "交付物"))
        )
        checks = []
        for rule in spec["requirements"]:
            if not isinstance(rule, dict):
                continue
            if rule.get("kind") == "review" and isinstance(rule.get("value"), str):
                checks.append(rule["value"])
            elif rule.get("kind") == "file" and isinstance(rule.get("value"), str):
                checks.append("必交文件 " + rule["value"])
        authority = "原始数据与独立复核" if mode == "report" else "本轮实物与独立审校"
        stages = ["准备说明", "准备或局部任务", "报告交付" if mode == "report" else "成品交付"]
    return dict(
        name=name, layer=layer, mode=mode, output=output, authority=authority, checks=checks, stages=stages
    )


def catalog(skills_root=None):
    """Read public metadata from installed skill directories only, never profiles or user outputs."""
    base = Path(skills_root or ROOT) / "builtin"
    items = []
    if base.is_symlink():
        return items
    for p in sorted(base.glob("*/SKILL.md")):
        path = p.with_name("generation.json")
        if p.is_symlink() or p.parent.is_symlink() or path.is_symlink():
            continue
        try:
            data = path.read_text("utf-8") if path.is_file() and path.stat().st_size <= 64 * 1024 else ""
            layer = re.search(r"(?m)^layer:\s*(\w+)", p.read_text("utf-8"))
            cap = describe(p.parent.name, layer[1] if layer else "", data)
            if cap:
                items.append(cap)
        except (OSError, UnicodeError):
            continue
    return items
