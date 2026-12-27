# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Offline monthly totals for the explicitly selected account and observation period."""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
import social_stats as ss


SCORE_WEIGHTS = {
    "engagement_vs_benchmark": 0.25,
    "follower_growth": 0.20,
    "top_post": 0.20,
    "schedule_execution": 0.15,
    "reach_trend": 0.20,
}


def load_input(path: Path) -> dict:
    if not path.exists():
        sys.exit(f"错误：未找到输入文件 {path}。请提供标准化的月度帖子 JSON。")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        sys.exit(f"错误：无法读取 {path}：{e}")


BASES = ("reach", "impressions", "views")


def _denominator(post, basis=None):
    """Select one declared basis, or the first known count including zero."""
    basis = basis or post.get("er_denominator") or post.get("denominator")
    if basis:
        if basis not in BASES:
            sys.exit("错误：请指定 reach、impressions 或 views 作为 er_denominator。")
        return post.get(basis), basis
    for key in BASES:
        if post.get(key) is not None:
            return post[key], key
    return None, None


def _identifier(row, *fields):
    for field in fields:
        value = row.get(field)
        if type(value) in (str, int) and str(value).strip():
            return str(value).strip()
    return None


def _account(row):
    return _identifier(row, "account_id", "accountId", "account")


def _owned_posts(data, posts, warnings):
    for key, getter, option in (("platform", lambda p: _identifier(p, "platform"), "--platform"),
                                ("account_id", _account, "--account-id")):
        target = getter(data)
        scopes = {getter(post) for post in posts}
        if not target and len(scopes) > 1:
            choices = "、".join(sorted(s for s in scopes if s))
            sys.exit(f"错误：存在多个或未标注的 {key}，请按来源拆分或指定 {option}（{choices}）。")
        target = target or next(iter(scopes))
        if target:
            if getter(data) and None in scopes and len(scopes) > 1 and scopes - {None, target}:
                sys.exit(f"错误：{key} 同时存在混合归属和未标注帖子，请为每条补齐 {key}。")
            scoped = [post for post in posts if getter(post) in (None, target)]
            if len(scoped) < len(posts):
                warnings.append(f"排除其他 {key} 的帖子 {len(posts) - len(scoped)} 条。")
            if not scoped:
                sys.exit(f"错误：未找到 {key}={target} 的帖子，请核对 {option}。")
            posts = scoped
        else:
            warnings.append(f"未提供 {key}，无法核验账号归属。")
        data[key] = target

    seen, unique = {}, []
    for post in posts:
        pid = _identifier(post, "post_id", "postId", "work_id", "workId", "id")
        if pid and pid in seen:
            if seen[pid] != post:
                sys.exit(f"错误：作品 {pid} 的同月记录冲突，请核对观察窗和版本后只保留一份。")
            continue
        if pid:
            seen[pid] = post
        unique.append({**post, "post_id": pid})
    if len(unique) < len(posts):
        warnings.append(f"按作品编号去除完全相同的重复记录 {len(posts)-len(unique)} 条。")
    if len(seen) < len(unique):
        warnings.append("部分帖子缺少作品编号，按原输入行保留，无法核对是否重复。")
    return unique


def _interactions(post):
    """互动总量仅在点赞、评论、收藏、分享均已知时计算。"""
    return _complete_sum(post.get(k) for k in ("likes", "comments", "saves", "shares"))


def _complete_sum(values):
    parts = list(values)
    return None if None in parts else sum(parts)


def _observation_posts(data, posts, warnings):
    month = data.get("month")
    if all(not post.get("date") for post in posts):
        warnings.append("缺少月份或逐帖日期，按已预筛选输入计算，无法核验观察窗。")
        return posts

    dated = []
    months = set()
    outside = undated = 0
    for post in posts:
        try:
            post_date = date.fromisoformat(post.get("date"))
        except (TypeError, ValueError):
            undated += 1
            continue
        post_month = post_date.isoformat()[:7]
        if not month or post_month == month:
            months.add(post_month)
            dated.append(post)
        else:
            outside += 1
    if not dated:
        sys.exit("错误：观察窗内没有可确认的帖子，请核对帖子日期与复盘月份。")
    if len(months) > 1:
        sys.exit("错误：输入跨月，请指定 --month 选择一个观察窗（" + "、".join(sorted(months)) + "）。")
    if not month:
        data["month"] = next(iter(months))
        warnings.append(f"依据逐帖日期确定复盘月份 {data['month']}。")
    if outside or undated:
        warnings.append(f"观察窗排除窗外帖子 {outside} 条、缺少有效日期帖子 {undated} 条。")
    return dated


def _rank(rows, metric):
    ranked = sorted((row for row in rows if row[metric] is not None),
                    key=lambda row: row[metric], reverse=True)
    return ranked[:3], ranked[-3:][::-1] if len(ranked) > 3 else []


def _rates(rows):
    valid = [r for r in rows if r["engagement_rate_pct"] is not None]
    bases = {r["er_denominator"] for r in rows if r["er_denominator"]}
    rates = [r["engagement_rate_pct"] for r in valid] if len(bases) == 1 else []
    return {
        "er_denominator": next(iter(bases)) if len(bases) == 1 else None,
        "known_rates": len(valid),
        "avg_engagement_rate_pct": ss.mean(rates),
        "median_engagement_rate_pct": ss.median(rates),
        "pooled_engagement_rate_pct": ss.engagement_rate(
            sum(r["interactions"] for r in valid), sum(r[r["er_denominator"]] for r in valid), as_percent=True
        ) if rates else None,
    }


def _groups(rows, key):
    groups = {}
    for row in rows:
        groups.setdefault(row.get(key) or "未分类", []).append(row)
    return {g: {"count": len(rs), **_rates(rs), "avg_reach": ss.mean([x["reach"] for x in rs]),
                "avg_saves": ss.mean([x["saves"] for x in rs])} for g, rs in groups.items()}


def _comparison(data, key, warnings):
    record = data.get(key) or {}
    if not record:
        return {}
    if (not data["platform"] or not data["account_id"]
            or _account(record) != data["account_id"] or record.get("platform") != data["platform"]):
        warnings.append(f"{key} 缺少一致的平台或账号归属，跳过比较。")
        return {}
    if key == "previous":
        month = data.get("month")
        expected = ((date.fromisoformat(month + "-01") - timedelta(days=1)).isoformat()[:7]
                    if month and month != "0001-01" else None)
        if not expected or record.get("month") != expected or not data["dated"]:
            warnings.append("缺少相邻月份依据，跳过环比。")
            return {}
    return record


def score_posts(data):
    if not isinstance(data, dict) or not isinstance(data.get("posts"), list) or not data["posts"]:
        sys.exit("错误：请在 posts 提供非空帖子数组。")
    if any(not isinstance(p, dict) for p in data["posts"]):
        sys.exit("错误：每条帖子需要是 JSON 对象。")
    if any(data.get(key) is not None and not isinstance(data[key], dict) for key in ("previous", "benchmark", "plan")):
        sys.exit("错误：previous、benchmark 和 plan 需要 JSON 对象或 null。")
    data = dict(data)
    warnings = []
    if data.get("month") is not None:
        try:
            month = data["month"]
            if date.fromisoformat(month + "-01").isoformat()[:7] != month:
                raise ValueError
        except (TypeError, ValueError):
            sys.exit("错误：复盘月份请填写有效的 YYYY-MM。")
    posts = _owned_posts(data, _observation_posts(data, data["posts"], warnings), warnings)
    data["dated"] = all(p.get("date") for p in posts)
    platform = data["platform"]
    selected = data.get("er_denominator") or data.get("denominator")
    per_post = []
    for p in posts:
        for field in (*BASES, "likes", "comments", "saves", "shares"):
            value = p.get(field)
            if value is not None and (type(value) not in (int, float) or value < 0 or
                                      isinstance(value, float) and not math.isfinite(value)):
                sys.exit(f"错误：{field} 需要非负数或 null，请核对作品 {p.get('post_id') or p.get('title')}。")
        inter = _interactions(p)
        denom, basis = _denominator(p, selected)
        score_inputs = {k: p.get(k) for k in ("views", "likes", "comments", "shares")}
        per_post.append({
            **{k: p.get(k) for k in ("post_id", "title", "date", "type", "pillar", *BASES,
                                      "likes", "comments", "saves", "shares")},
            "account_id": data["account_id"], "platform": platform,
            "interactions": inter, "er_denominator": basis,
            "engagement_rate_pct": ss.engagement_rate(inter, denom, as_percent=True),
            "er_status": ("missing_denominator" if denom is None else "zero_denominator" if denom == 0
                          else "missing_interactions" if inter is None else "known"),
            "engagement_score": ss.engagement_score(**score_inputs)
            if None not in score_inputs.values() else None,
        })

    rank_name = "saves" if (platform or "").lower() in ("xiaohongshu", "小红书", "xhs") else "engagement_rate_pct"
    snapshot = {
        "post_count": len(per_post), **_rates(per_post),
        "total_reach": _complete_sum(r["reach"] for r in per_post),
        "total_interactions": _complete_sum(r["interactions"] for r in per_post),
        "followers": data.get("followers"),
    }
    prev = _comparison(data, "previous", warnings)
    benchmark = _comparison(data, "benchmark", warnings)
    prev_basis = prev.get("er_denominator") or prev.get("denominator")
    benchmark_basis = benchmark.get("er_denominator") or benchmark.get("denominator")
    by_basis = {}
    for basis in BASES:
        rows = [r for r in per_post if r["er_denominator"] == basis]
        if not rows:
            continue
        top, bottom = _rank(rows, rank_name)
        rates = _rates(rows)
        by_basis[basis] = {
            **rates, "post_count": len(rows), "top3": top, "bottom3": bottom,
            "by_pillar": _groups(rows, "pillar"), "by_format": _groups(rows, "type"),
            "engagement_rate_pct_change": ss.pct_change(
                rates["avg_engagement_rate_pct"], prev.get("avg_engagement_rate_pct") if prev_basis == basis else None
            ),
        }
    basis = snapshot["er_denominator"]
    avg_er = snapshot["avg_engagement_rate_pct"]
    if len(by_basis) > 1:
        warnings.append("互动率分母不同，已按 reach、impressions、views 分组，请按组查看均值、排名和环比。")
    top3, bottom3 = _rank(per_post, rank_name) if basis or rank_name == "saves" else ([], [])
    if prev.get("avg_engagement_rate_pct") is not None and prev_basis not in by_basis:
        warnings.append("上月互动率缺少相同分母，跳过互动率环比。")
    mom = {
        "engagement_rate_pct_change": by_basis.get(basis, {}).get("engagement_rate_pct_change"),
        "reach_change_pct": ss.pct_change(snapshot["total_reach"], prev.get("reach")),
        "followers_change": data.get("followers_change"),
    }
    data["benchmark"] = benchmark if basis and basis == benchmark_basis else {}
    internal_score = _internal_score(data, per_post, top3, avg_er, mom, warnings)
    if snapshot["known_rates"] < len(per_post):
        warnings.append(f"互动率按有效数据计算，覆盖 {snapshot['known_rates']}/{len(per_post)} 条帖子。")
    if snapshot["total_reach"] is None or snapshot["total_interactions"] is None:
        warnings.append("有帖子缺少触达或互动数据，对应月度总量留空。")
    if len(per_post) < 5:
        warnings.append(ss.sample_warning(len(per_post), 5, "本月帖子"))
    return {
        "month": data.get("month"), "platform": platform, "account_id": data["account_id"],
        "rank_by": rank_name, "account_snapshot": snapshot, "per_post": per_post,
        "top3": top3, "bottom3": bottom3, "by_denominator": by_basis,
        "by_pillar": _groups(per_post, "pillar"), "by_format": _groups(per_post, "type"),
        "month_over_month": mom, "internal_score": internal_score, "warnings": warnings,
    }


def _internal_score(data, per_post, top3, avg_er, mom, warnings):
    """加权内部评分 1-10。缺失维度剔除并重新归一化。"""
    comps = {}

    # 互动率 vs 基准：avg_er / benchmark_avg 映射到 0-10（达标=6）
    bench = (data.get("benchmark") or {}).get("engagement_rate_avg")
    if avg_er is not None and bench:
        ratio = avg_er / (bench * 100 if bench < 1 else bench)
        comps["engagement_vs_benchmark"] = ss.scale_to_range(ratio, 0.5, 1.5, 0, 10)
    else:
        warnings.append("内部评分：缺基准或互动率，跳过'互动率vs基准'维度")

    # 粉丝增长趋势：followers_change 相对基数映射
    fc = data.get("followers_change")
    followers = data.get("followers")
    if fc is not None and followers is not None and followers - fc > 0:
        growth_pct = ss.pct_change(followers, followers - fc)
        comps["follower_growth"] = ss.scale_to_range(growth_pct, -2, 5, 0, 10)
    elif fc is not None:
        warnings.append("期初粉丝数未知或非正，跳过粉丝增长率评分。")

    # 最佳帖子表现：Top1 互动率相对全月均值
    if top3 and avg_er:
        t1 = top3[0].get("engagement_rate_pct")
        if t1 is not None:
            comps["top_post"] = ss.scale_to_range(
                ss.safe_div(t1, avg_er), 1.0, 3.0, 5, 10)

    # 排期执行率：实际 / 计划
    plan = (data.get("plan") or {}).get("planned_posts")
    if plan:
        rate = ss.safe_div(len(per_post), plan)
        comps["schedule_execution"] = ss.scale_to_range(rate, 0.5, 1.0, 0, 10)

    # 触达趋势：环比方向
    rc = mom.get("reach_change_pct")
    if rc is not None:
        comps["reach_trend"] = ss.scale_to_range(rc, -20, 20, 0, 10)

    score = ss.weighted_score(comps, SCORE_WEIGHTS)
    return {
        "score_1to10": round(score, 1) if score is not None else None,
        "components": comps,
        "dimensions_used": list(comps.keys()),
        "note": "缺数据的维度已剔除并重新归一化权重",
    }


def cmd_score(args):
    data = load_input(Path(args.input))
    for name in ("month", "account_id", "platform", "er_denominator"):
        value = getattr(args, name, None)
        if value:
            if not isinstance(data, dict):
                sys.exit("错误：月度输入须为 JSON 对象。")
            original = _account(data) if name == "account_id" else data.get(name)
            if original and original != value:
                sys.exit(f"错误：参数与月度输入的 {name} 不一致，请核对数据范围。")
            data[name] = value
    print(json.dumps(score_posts(data), ensure_ascii=False, indent=2))


def build_parser():
    p = argparse.ArgumentParser(description="月度社媒复盘的确定性计算")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score", help="逐帖评分+互动率+环比+加权内部评分")
    s.add_argument("--input", required=True, help="标准化月度帖子 JSON 路径")
    s.add_argument("--account-id", help="选择一个经营账号")
    s.add_argument("--month", help="选择复盘月份 YYYY-MM")
    s.add_argument("--platform", help="选择一个平台")
    s.add_argument("--denominator", dest="er_denominator", choices=BASES, help="统一使用指定的互动率分母")
    s.set_defaults(func=cmd_score)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
