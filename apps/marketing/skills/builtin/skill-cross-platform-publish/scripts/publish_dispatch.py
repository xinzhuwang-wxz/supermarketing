#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""publish_dispatch.py — 跨平台一键发布的派发规划（平台约束注册表 + 派发计划）。

一份内容 → 多平台发布。本脚本提供：各平台的格式约束（字数/比例/标签上限/内容类型）、
平台→发布 SKILL 的路由、以及"派发计划"生成（校验内容是否越限、给出每个平台该调哪个 publisher）。

实际的按平台改写（标题/正文/标签本地化）由 LLM 完成；实际发布由各平台 publisher SKILL 执行。
本脚本是确定性的"约束检查 + 路由 + 计划"，可离线测试。

子命令：
    platforms  列出支持的平台及约束
    plan       读内容清单 → 输出每平台派发计划（校验越限 + 路由到 publisher）
    selftest   自检

用法举例：
    publish_dispatch.py platforms
    publish_dispatch.py plan --manifest content.json
    echo '{...}' | publish_dispatch.py plan --manifest -
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

# 平台注册表：约束 + 对应发布 SKILL
# title/body 上限为字符数；0 表示无硬限或不适用。aspect 为推荐视频比例。
PLATFORMS: dict[str, dict] = {
    "xiaohongshu": {"publisher": "skill-xhs-publisher", "types": ["image", "video"],
                    "title": 20, "body": 1000, "tags": 10, "aspect": "3:4/9:16",
                    "note": "标题≤20字；图 3:4 或 1:1，视频竖版；话题#放正文"},
    "douyin": {"publisher": "skill-douyin-upload", "types": ["video", "image"],
               "title": 30, "body": 1000, "tags": 5, "aspect": "9:16",
               "note": "作品标题≤30字（发布脚本硬限）；文案/简介另计；竖版 9:16；话题# 3-5 个"},
    "wechat": {"publisher": "skill-wechat-publisher", "types": ["article"],
               "title": 64, "body": 0, "tags": 0, "aspect": "-",
               "note": "公众号图文；首图 2.35:1；正文富文本"},
    "bilibili": {"publisher": "skill-bilibili-upload", "types": ["video"],
                 "title": 80, "body": 2000, "tags": 10, "aspect": "16:9",
                 "note": "标题≤80字；横版 16:9 为主；分区+标签必填"},
    "kuaishou": {"publisher": "skill-kuaishou-upload", "types": ["video", "image"],
                 "title": 500, "body": 500, "tags": 5, "aspect": "9:16",
                 "note": "竖版 9:16；描述含话题#"},
    "weixin-channels": {"publisher": "skill-channels-upload", "types": ["video"],
                        "title": 22, "body": 1000, "tags": 5, "aspect": "9:16",
                        "note": "视频号；标题短≤22字；竖版；可带话题与位置"},
    "zhihu": {"publisher": "skill-zhihu-publisher", "types": ["article", "answer"],
              "title": 100, "body": 0, "tags": 5, "aspect": "-",
              "note": "文章/回答；专业排版；话题标签"},
    "toutiao": {"publisher": "skill-toutiao-publisher", "types": ["article"],
                "title": 30, "body": 0, "tags": 5, "aspect": "-",
                "note": "头条号图文；标题≤30字；资讯式长文 800-2500 字；话题≤5 个；可存草稿"},
}


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def cmd_platforms(_a) -> int:
    print(f"支持 {len(PLATFORMS)} 个平台：\n")
    for name, c in PLATFORMS.items():
        tl = f"标题≤{c['title']}" if c["title"] else "标题无限"
        print(f"  {name:16s} → {c['publisher']}")
        print(f"    类型 {'/'.join(c['types'])} · {tl} · 标签≤{c['tags']} · 比例 {c['aspect']}")
        print(f"    {c['note']}")
    return 0


def _check_platform(name: str, content: dict) -> dict:
    """对单平台做约束检查，返回派发条目（含 warnings）。"""
    if name not in PLATFORMS:
        return {"platform": name, "ok": False,
                "error": f"未知平台（支持：{', '.join(PLATFORMS)}）"}
    c = PLATFORMS[name]
    warns: list[str] = []
    title = content.get("title", "") or ""
    body = content.get("body", "") or ""
    tags = content.get("tags", []) or []
    mtype = content.get("media_type", "")

    if c["title"] and len(title) > c["title"]:
        warns.append(f"标题 {len(title)}>{c['title']} 字，需精简/截断")
    if c["body"] and len(body) > c["body"]:
        warns.append(f"正文 {len(body)}>{c['body']} 字，需精简")
    if c["tags"] and len(tags) > c["tags"]:
        warns.append(f"标签 {len(tags)}>{c['tags']} 个，需删减")
    if mtype and mtype not in c["types"]:
        warns.append(f"内容类型 {mtype} 与该平台支持 {c['types']} 不符（需换形式或转制）")

    publisher = "skill-zhihu-answer" if name == "zhihu" and mtype == "answer" else c["publisher"]
    if content.get("simulation"):
        action = "仅供演练，不调用发布接口"
    elif content.get("pending") or warns:
        action = "先核对待确认项和平台要求，再交由人工审核"
    else:
        action = f"待人工确认后交给 {publisher} 处理"
    return {"platform": name, "ok": True, "publisher": publisher,
            "recommend_aspect": c["aspect"], "constraints_note": c["note"],
            "warnings": warns,
            "action": action}


def _load_manifest(source: str) -> tuple[dict, list[str]]:
    raw = sys.stdin.read() if source == "-" else _read(source)
    try:
        m = json.loads(raw)
    except json.JSONDecodeError as e:
        _die(f"manifest 不是有效 JSON：{e}")
    if not isinstance(m, dict):
        _die("manifest 必须是 JSON 对象")
    content = m.get("content", {})
    platforms = m.get("platforms", [])
    if not isinstance(content, dict):
        _die("manifest.content 必须是 JSON 对象")
    if not isinstance(platforms, list) or any(not isinstance(name, str) or not name.strip()
                                              for name in platforms):
        _die("manifest.platforms 必须是非空平台名组成的列表")
    if not platforms:
        _die("manifest.platforms 为空（需目标平台列表）")
    for field in ("title", "body", "media_type"):
        if content.get(field) is not None and not isinstance(content[field], str):
            _die(f"manifest.content.{field} 必须是字符串")
    tags = content.get("tags")
    if tags is not None and (not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags)):
        _die("manifest.content.tags 必须是字符串列表")
    if 'simulation' in content and not isinstance(content['simulation'], bool):
        _die('manifest.content.simulation 必须是布尔值')
    pending = content.get('pending')
    if pending is not None and (not isinstance(pending, list) or any(not isinstance(value, str) for value in pending)):
        _die('manifest.content.pending 必须是字符串列表')
    aliases = {"wechat-oa": "wechat"}
    platforms = [name.strip() for name in platforms]
    return content, list(dict.fromkeys(aliases.get(name, name) for name in platforms))


def cmd_plan(a) -> int:
    content, platforms = _load_manifest(a.manifest)
    plan = [_check_platform(p, content) for p in platforms]
    out = {"content_title": content.get("title", ""),
           "target_count": len(platforms),
           "dispatch": plan,
           "simulation": bool(content.get("simulation")),
           "pending": content.get("pending") or [],
           "hint": "仅供本地演练，未提交平台。" if content.get("simulation")
                   else "这是派发计划。请逐项核对平台、账号、稿件和待确认项，最终由人确认发布。"}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _read(path: str) -> str:
    p = Path(path).expanduser()
    if not p.is_file():
        _die(f"manifest 不存在：{p}")
    return p.read_text(encoding="utf-8")


def cmd_prepare(a) -> int:
    content, platforms = _load_manifest(a.manifest)
    body = content.get('body') or ''
    if not body.strip():
        _die('请先提供本地交接正文')
    if any(platform not in PLATFORMS for platform in platforms):
        _die('目标平台不在本产品列表，未保存交接稿')
    labels = dict(xiaohongshu='小红书', douyin='抖音', wechat='公众号', bilibili='B站', kuaishou='快手',
                  zhihu='知乎', toutiao='今日头条', **{'weixin-channels': '视频号'})
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'shared' / 'scripts'))
    from output_paths import OUTPUTS_DIR, validate_output_path

    outputs = OUTPUTS_DIR
    outputs.mkdir(parents=True, exist_ok=True)
    package = Path(tempfile.mkdtemp(prefix='跨平台交接-', dir=outputs))
    files = []
    for platform in platforms:
        label = labels[platform]
        content_title = content.get('title') or '待确认'
        tags = '、'.join(content.get('tags') or []) or '未提供'
        filename = validate_output_path(package / f'{label}-人工交接稿.md', create_parent=True)
        header = f'# {label} · 人工交接稿\n\n- 待审核，未提交平台。\n- 标题：{content_title}\n- 标签：{tags}\n'
        if content.get('simulation'):
            header += '- 来源：虚构演练，仅供内部验收。\n'
        if content.get('pending'):
            header += f"- 待确认项：{'、'.join(content['pending'])}\n"
        filename.write_text(f"{header}\n## 原文\n\n{body}\n", encoding='utf-8')
        files.append(filename.relative_to(outputs).as_posix())
    print(json.dumps({'files': files}, ensure_ascii=False))
    return 0


def cmd_selftest(_a) -> int:
    print("publish_dispatch 自检 ...", file=sys.stderr)
    # 路由映射存在
    assert PLATFORMS["xiaohongshu"]["publisher"] == "skill-xhs-publisher"
    assert PLATFORMS["toutiao"]["publisher"] == "skill-toutiao-publisher"
    # 头条标题上限 30 字：31 字应告警，30 字不应告警
    over = _check_platform("toutiao", {"title": "标" * 31, "media_type": "article"})
    assert any("标题" in w for w in over["warnings"]), "头条标题超长未告警"
    fit = _check_platform("toutiao", {"title": "标" * 30, "tags": ["a"],
                                      "media_type": "article"})
    assert not fit["warnings"], f"头条合规内容不应告警：{fit}"
    # 约束检查：超长标题应告警
    r = _check_platform("xiaohongshu", {"title": "一" * 30, "tags": list(range(12)),
                                        "media_type": "article"})
    assert r["ok"] and r["warnings"], "越限内容应产生 warnings"
    assert any("标题" in w for w in r["warnings"]), "标题超长未告警"
    assert any("标签" in w for w in r["warnings"]), "标签超量未告警"
    assert any("类型" in w for w in r["warnings"]), "类型不符未告警"
    # 合规内容无告警
    ok = _check_platform("douyin", {"title": "短标题", "tags": ["a", "b"],
                                    "media_type": "video"})
    assert ok["ok"] and not ok["warnings"], f"合规内容不应告警：{ok}"
    # 未知平台
    bad = _check_platform("nope", {})
    assert not bad["ok"], "未知平台应 ok=False"
    # plan 端到端（stdin 风格）
    m = {"content": {"title": "测试", "body": "正文", "tags": ["x"], "media_type": "video"},
         "platforms": ["douyin", "bilibili", "kuaishou"]}
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "m.json"
        f.write_text(json.dumps(m), encoding="utf-8")
        # 直接调用 _check_platform 汇总（cmd_plan 打印到 stdout）
        plan = [_check_platform(p, m["content"]) for p in m["platforms"]]
        assert len(plan) == 3 and all(x["ok"] for x in plan), "plan 生成异常"
        assert plan[0]["publisher"] == "skill-douyin-upload"
    print("✅ selftest 通过（约束检查/告警/路由/plan）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="跨平台一键发布派发规划（平台约束注册表 + 路由 + 计划）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("platforms", help="列出支持平台及约束").set_defaults(func=cmd_platforms)

    p = sub.add_parser("plan", help="内容清单 → 派发计划")
    p.add_argument("--manifest", required=True, help="内容清单 JSON 路径（- 为 stdin）")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser('prepare', help='仅保存各平台本地交接稿，保留旧文件')
    p.add_argument('--manifest', required=True)
    p.set_defaults(func=cmd_prepare)

    sub.add_parser("selftest", help="自检").set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
