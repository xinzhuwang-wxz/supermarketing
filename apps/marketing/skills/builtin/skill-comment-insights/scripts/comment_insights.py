#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""comment_insights.py — 评论区量化分析（情感 + 高频词 + 需求/吐槽挖掘）。

对一批评论做确定性量化分析，为内容复盘与选题反哺提供数据：
    情感分析   SnowNLP 基线 + 社媒情感词典修正 → 正/中/负分布 + 代表评论
    高频词/短语 jieba 分词 + 词性过滤 + 停用词 → Top 词与 2-gram 短语
    诉求挖掘   规则识别 需求/疑问/吐槽/求购 → 计数 + 例子（喂给选题）

与 skill-community-ops 的边界：community-ops 是"怎么回评论 + 危机应对"（运营动作）；
本 SKILL 是"评论区说了什么"（量化洞察）。与 xhs-analyzer：那个负责抓评论，本脚本负责分析。

依赖：jieba + snownlp（`pip install jieba snownlp`）。

子命令：
    analyze    分析评论（txt 每行一条 / json 数组 / csv 指定列）
    selftest   自检

用法举例：
    comment_insights.py analyze -i comments.txt
    comment_insights.py analyze -i comments.csv --column content --top 20 -o report.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# ── 社媒情感词典（对 SnowNLP 基线做修正，覆盖网络用语） ──────────────
_POS_WORDS = set("""
好 喜欢 爱了 绝了 绝绝子 yyds 神器 推荐 种草 好用 值 值得 赞 棒 太棒 厉害 优秀 完美
香 真香 可爱 好看 划算 满意 惊喜 惊艳 治愈 舒服 期待 支持 感谢 谢谢 强 强推 爱 心动
喜欢 好评 靠谱 良心 实用 干货 收藏 有用 nice 顶 牛 赞美 温柔 好吃 美 帅 甜 稳
""".split())
_NEG_WORDS = set("""
差 垃圾 退 退货 坑 避雷 踩雷 翻车 失望 难用 难看 贵 死贵 骗 骗人 假 假货 烂 无语 恶心
后悔 浪费 拉胯 雷 别买 劝退 敷衍 套路 难吃 尬 水 割韭菜 智商税 差评 一般 一般般 糊弄
坑爹 恶臭 反感 讨厌 崩 卡 bug 退款 客服 态度差 不值 踩坑 慎买 难受 恶评 抵制
""".split())

# ── 停用词（高频功能词 / 语气词，分词后剔除） ─────────────────────────
_STOPWORDS = set("""
的 了 是 我 你 他 她 它 们 这 那 有 和 就 都 而 及 与 或 一个 一 也 在 不 得 着 过 呢 吧
啊 呀 吗 嘛 哦 哈 嗯 呵 么 啦 嘞 咯 唉 哎 但 但是 因为 所以 如果 虽然 然后 还 还是 很
太 挺 非常 真的 真 好 感觉 觉得 自己 什么 怎么 这个 那个 这样 那样 一下 一点 有点 就是
可以 没有 不是 这么 那么 现在 已经 应该 可能 大家 我们 你们 他们 东西 时候 之后 之前
知道 看到 觉得 一直 直接 完全 而且 只是 这种 那种 不会 会 让 被 把 给 对 从 向 到 用
""".split())

_KEEP_FLAGS = ("n", "nr", "ns", "nt", "nz", "vn", "v", "a", "an", "l", "i")  # 名/动/形/成语等
_DEMAND_RE = re.compile(r"(求|想要|想买|在哪买|哪里买|求链接|链接|多少钱|价格|怎么买|"
                        r"能不能|可不可以|会不会|求教程|出个|教程|怎么做|求推荐|求同款)")
_COMPLAINT_RE = re.compile(r"(差|垃圾|退|坑|避雷|踩雷|翻车|失望|难用|贵|骗|假|烂|后悔|"
                           r"浪费|拉胯|劝退|套路|智商税|差评|慎买|退款|态度差)")
_QUESTION_RE = re.compile(r"[?？]")
_REVIEW_LABELS = ("question", "praise", "improvement", "complaint", "other")


def _die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def _load_comments(path: str, column: str | None) -> list[str]:
    p = Path(path).expanduser()
    if not p.is_file():
        _die(f"评论文件不存在：{p}")
    suf = p.suffix.lower()
    raw = p.read_text(encoding="utf-8-sig", errors="replace")
    out: list[str] = []
    if suf == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            _die(f"评论 JSON 格式无效（第 {exc.lineno} 行）")
        if isinstance(data, dict):
            data = data.get("comments", data.get("data", []))
        if not isinstance(data, list):
            _die("评论 JSON 需要数组，或包含数组的 comments / data 字段。")
        for item in data:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                out.append(str(item.get(column or "content")
                               or item.get("text") or item.get("comment") or ""))
    elif suf == ".csv":
        import csv
        import io
        reader = csv.DictReader(io.StringIO(raw))
        col = column or "content"
        if reader.fieldnames and col not in reader.fieldnames:
            col = reader.fieldnames[0]
        for r in reader:
            out.append((r.get(col) or "").strip())
    else:  # txt：每行一条
        out = [ln.strip() for ln in raw.splitlines()]
    out = [c for c in (x.strip() for x in out) if c]
    if not out:
        _die("未读到任何评论。")
    return out


def _sentiment(text: str) -> float:
    """SnowNLP 基线 + 词典修正，返回 [0,1]。"""
    from snownlp import SnowNLP
    try:
        base = SnowNLP(text).sentiments
    except Exception:
        base = 0.5
    pos = sum(1 for w in _POS_WORDS if w in text)
    neg = sum(1 for w in _NEG_WORDS if w in text)
    score = base + (pos - neg) * 0.15
    return max(0.0, min(1.0, score))


def _classify(score: float) -> str:
    if score >= 0.6:
        return "positive"
    if score <= 0.4:
        return "negative"
    return "neutral"


def _keywords(comments: list[str], top: int) -> tuple[list, list]:
    import jieba.posseg as pseg
    word_freq: dict[str, int] = {}
    phrase_freq: dict[str, int] = {}
    for c in comments:
        kept = []
        for w, flag in pseg.cut(c):
            w = w.strip()
            if (len(w) >= 2 and w not in _STOPWORDS
                    and any(flag.startswith(f) for f in _KEEP_FLAGS)
                    and not w.isdigit()):
                word_freq[w] = word_freq.get(w, 0) + 1
                kept.append(w)
        for i in range(len(kept) - 1):  # 相邻 2-gram 短语
            ph = kept[i] + kept[i + 1]
            phrase_freq[ph] = phrase_freq.get(ph, 0) + 1
    words = sorted(word_freq.items(), key=lambda x: -x[1])[:top]
    phrases = [(p, n) for p, n in sorted(phrase_freq.items(), key=lambda x: -x[1])
               if n >= 2][:max(5, top // 2)]
    return words, phrases


def _local_date(value: object, field: str) -> date:
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            pass
        else:
            if parsed.isoformat() == value:
                return parsed
    raise ValueError(f"{field} 需要 YYYY-MM-DD 日期。")


def _reviewed_report(data: object) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("comments"), list):
        raise ValueError("复核输入需要包含 comments 数组的 JSON 对象。")
    sample_kind = data.get("sample_kind")
    source = data.get("source")
    if sample_kind not in ("synthetic", "observed") or not isinstance(source, str) or not source.strip():
        raise ValueError("请提供 sample_kind（synthetic 或 observed）及样本来源 source。")
    window = data.get("observation_window")
    if not isinstance(window, dict):
        raise ValueError("请提供 observation_window。")
    start = _local_date(window.get("start"), "观察窗开始日")
    end = _local_date(window.get("end"), "观察窗结束日")
    if start > end:
        raise ValueError("观察窗开始日不能晚于结束日。")
    timezone = window.get("timezone")
    if not isinstance(timezone, str) or not timezone:
        raise ValueError("观察窗需要 IANA 时区。")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("观察窗需要有效的 IANA 时区。") from exc

    included = []
    excluded = []
    seen = set()
    for row in data["comments"]:
        if not isinstance(row, dict):
            raise ValueError("复核评论需要 JSON 对象。")
        source_id = row.get("id")
        if not ((type(source_id) is int) or (isinstance(source_id, str) and source_id.strip())):
            raise ValueError("每条评论需要来源编号 id。")
        normalized_id = str(source_id).strip()
        if normalized_id in seen:
            raise ValueError(f"重复评论编号：{source_id}")
        seen.add(normalized_id)

        content = row.get("content")
        row_date = row.get("date")
        if row_date is None:
            excluded.append({"id": source_id, "reason": "missing_date"})
            continue
        if not start <= _local_date(row_date, f"评论 {source_id} 日期") <= end:
            excluded.append({"id": source_id, "reason": "outside_window"})
            continue
        if content is None or (isinstance(content, str) and not content.strip()):
            excluded.append({"id": source_id, "reason": "missing_content"})
            continue
        if not isinstance(content, str):
            raise ValueError(f"评论 {source_id} 的 content 需要字符串。")
        labels = row.get("labels")
        if (not isinstance(labels, list) or not labels
                or any(label not in _REVIEW_LABELS for label in labels)
                or len(labels) != len(set(labels))):
            raise ValueError(f"评论 {source_id} 需要显式提供互不重复的 labels。")
        likes = row.get("likes")
        if likes is not None and (type(likes) is not int or likes < 0):
            raise ValueError(f"评论 {source_id} 的 likes 需要非负整数或 null。")
        included.append({"id": source_id, "date": row_date, "content": content, "labels": labels, "likes": likes})

    if not included:
        raise ValueError("观察窗内没有可复核的评论。")
    sample_size = len(included)
    categories = {}
    for label in _REVIEW_LABELS:
        ids = [row["id"] for row in included if label in row["labels"]]
        categories[label] = {"ids": ids, "count": len(ids), "denominator": sample_size, "ratio": len(ids) / sample_size}
    known_likes = [row["likes"] for row in included if row["likes"] is not None]
    sample_note = ("内部演练样例，比例仅描述输入文本。" if sample_kind == "synthetic"
                   else "比例仅描述当前观察窗内纳入复核的评论样本。")
    return {
        "sample_kind": sample_kind,
        "source": source,
        "observation_window": {"start": start.isoformat(), "end": end.isoformat(), "timezone": timezone},
        "sample_note": sample_note,
        "inference_status": "待验证",
        "total": sample_size,
        "comments": included,
        "excluded": excluded,
        "categories": categories,
        "overlap_ids": [row["id"] for row in included if len(row["labels"]) > 1],
        "likes": {
            "known_count": len(known_likes),
            "missing_count": sample_size - len(known_likes),
            "known_sum": sum(known_likes) if known_likes else None,
        },
    }


def _report_path(source: str, path: str) -> Path:
    try:
        src = Path(source).expanduser().resolve()
        out = Path(path).expanduser().resolve()
        if src == out or (src.exists() and out.exists() and src.samefile(out)):
            _die("报告和原始评论指向同一文件，请用 --output 指定另一个报告路径。")
        return out
    except (OSError, RuntimeError) as exc:
        _die(f"无法核对输入与报告路径，请检查 --output：{exc}")


def _write_report(report: dict, out: Path) -> None:
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=out.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(tmp, out)
        finally:
            Path(tmp).unlink(missing_ok=True)
    except OSError as exc:
        _die(f"无法保存评论报告，请检查 --output：{exc}")
    print(f"✅ 报告 → {out}")


def cmd_analyze(a) -> int:
    output = _report_path(a.input, a.output) if a.output else None
    if a.reviewed:
        try:
            data = json.loads(Path(a.input).expanduser().read_text(encoding="utf-8-sig"))
            report = _reviewed_report(data)
        except (OSError, ValueError) as exc:
            _die(str(exc))
        if output:
            _write_report(report, output)
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    comments = _load_comments(a.input, a.column)
    n = len(comments)

    # 情感
    buckets = {"positive": [], "neutral": [], "negative": []}
    scored = []
    for c in comments:
        s = _sentiment(c)
        lab = _classify(s)
        buckets[lab].append((c, s))
        scored.append((c, s, lab))
    dist = {k: len(v) for k, v in buckets.items()}

    def _reps(label, k=3, reverse=True):
        items = sorted(buckets[label], key=lambda x: x[1], reverse=reverse)
        return [c for c, _ in items[:k]]

    # 高频词
    words, phrases = _keywords(comments, a.top)

    # 诉求挖掘
    demands = [c for c in comments if _DEMAND_RE.search(c)]
    complaints = [c for c in comments if _COMPLAINT_RE.search(c)]
    questions = [c for c in comments if _QUESTION_RE.search(c)]

    report = {
        "total": n,
        "sentiment": {
            "distribution": dist,
            "ratio": {k: round(v / n, 3) for k, v in dist.items()},
            "positive_examples": _reps("positive"),
            "negative_examples": _reps("negative", reverse=False),
        },
        "keywords": [{"word": w, "count": c} for w, c in words],
        "phrases": [{"phrase": p, "count": c} for p, c in phrases],
        "demands": {"count": len(demands), "examples": demands[:5]},
        "complaints": {"count": len(complaints), "examples": complaints[:5]},
        "questions": {"count": len(questions), "examples": questions[:5]},
    }

    if output:
        _write_report(report, output)
    # 可读摘要
    r = report["sentiment"]["ratio"]
    print(f"\n评论分析（共 {n} 条）")
    print(f"  情感：😊正 {r['positive']:.0%} · 😐中 {r['neutral']:.0%} · 😠负 {r['negative']:.0%}")
    print(f"  高频词：{'、'.join(w['word'] for w in report['keywords'][:10])}")
    if report["phrases"]:
        print(f"  高频短语：{'、'.join(p['phrase'] for p in report['phrases'][:5])}")
    print(f"  诉求 {report['demands']['count']} · 吐槽 {report['complaints']['count']} · "
          f"提问 {report['questions']['count']}")
    if not a.output:
        print("\n" + json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_selftest(_a) -> int:
    print("comment_insights 自检 ...", file=sys.stderr)
    sample = [
        "这个真的绝绝子！强烈推荐，太好用了", "yyds 爱了爱了，好看又划算",
        "质量太差了，完全是智商税，退货！", "避雷！用了翻车，浪费钱后悔",
        "还行吧，中规中矩", "请问在哪买？求链接", "能不能出个教程？想学",
        "客服态度差，退款都不给", "包装一般，东西还可以", "求同款！多少钱",
    ]
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "c.txt"
        f.write_text("\n".join(sample), encoding="utf-8")
        comments = _load_comments(str(f), None)
        assert len(comments) == 10, "读取条数不对"

        # 情感方向
        assert _classify(_sentiment("绝绝子！强烈推荐太好用了")) == "positive"
        assert _classify(_sentiment("太差了智商税退货避雷")) == "negative"

        # 关键词提取（应含内容词，不含停用词）
        words, phrases = _keywords(comments, 20)
        wset = {w for w, _ in words}
        assert wset, "未提取到关键词"
        assert "的" not in wset and "了" not in wset, "停用词未过滤"

        # 诉求 / 吐槽识别
        demands = [c for c in comments if _DEMAND_RE.search(c)]
        complaints = [c for c in comments if _COMPLAINT_RE.search(c)]
        assert len(demands) >= 3, f"需求识别偏少：{demands}"
        assert len(complaints) >= 2, f"吐槽识别偏少：{complaints}"

        # 端到端 analyze（写文件）
        outp = Path(td) / "r.json"
        cmd_analyze(argparse.Namespace(input=str(f), column=None, top=15, output=str(outp), reviewed=False))
        rep = json.loads(outp.read_text(encoding="utf-8"))
        assert rep["total"] == 10
        assert sum(rep["sentiment"]["distribution"].values()) == 10, "情感分布和≠总数"
        assert rep["demands"]["count"] >= 3 and rep["complaints"]["count"] >= 2
    print("✅ selftest 通过（读取/情感方向/关键词过滤/诉求识别/端到端）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="评论区量化分析（情感 + 高频词 + 诉求挖掘）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("analyze", help="分析评论")
    p.add_argument("-i", "--input", required=True, help="txt(每行一条)/json/csv")
    p.add_argument("--column", help="csv/json 的评论字段名（默认 content）")
    p.add_argument("--top", type=int, default=20, help="高频词 Top N（默认 20）")
    p.add_argument("--reviewed", action="store_true", help="用显式编号、分类和观察窗复算 JSON 样本")
    p.add_argument("-o", "--output", help="报告 JSON 输出路径")
    p.set_defaults(func=cmd_analyze)

    sub.add_parser("selftest", help="自检").set_defaults(func=cmd_selftest)

    a = ap.parse_args()
    if not getattr(a, "func", None):
        ap.print_help()
        return 1
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
