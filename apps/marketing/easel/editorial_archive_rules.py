"""Read projections of editorial event history and editor decisions, with no runner dependency."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def event_key(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


def _instant(stamp):
    dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone(timedelta(hours=8)))


def _url(value):
    u = urlsplit(value)
    if u.scheme not in {"http", "https"} or not u.hostname or u.username or u.password:
        raise ValueError("来源需要公开原链")
    tracking = {"fbclid", "gclid", "spm", "xsec_token", "xsec_source"}
    query = [
        (k, v)
        for k, v in parse_qsl(u.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in tracking
    ]
    return urlunsplit((u.scheme, u.netloc.lower(), u.path, urlencode(query), u.fragment))


def event_index(state):
    """Resolve aliases while leaving historical event IDs, sources and timelines intact."""
    events = state["events"]
    roots, rows = {}, {}
    for key in events:
        root, seen = key, set()
        while True:
            if root in seen or root not in events:
                raise ValueError("事件归并指向缺失或循环")
            seen.add(root)
            if not events[root].get("merged_into"):
                break
            root = events[root]["merged_into"]
        roots[key] = root
        base, source = events[root], events[key]
        row = rows.setdefault(root, {**base, "members": [], "origins": {}, "angles": [], "timeline": []})
        row["members"].append(key)
        row["angles"].extend(source["angles"])
        row["timeline"].extend(source["timeline"])
        for url, mids in source["origins"].items():
            if not set(mids).issubset(source["timeline"]):
                raise ValueError("事件出处缺少对应时间线")
            row["origins"][url] = list(dict.fromkeys(row["origins"].get(url, []) + mids))
        watch = source.get("watch") or {}
        prior = (row.get("watch") or {}).get("next")
        if (
            not base.get("watch")
            and not base["angles"]
            and watch.get("next")
            and (not prior or _instant(watch["next"]) < _instant(prior))
        ):
            row["watch"] = watch
        if source.get("recheck"):
            row["recheck"] = source["recheck"]

    def published(mid):
        stamp = state["materials"][mid].get("published")
        return _instant(stamp).timestamp() if stamp else float("inf")

    for row in rows.values():
        row["timeline"] = sorted(dict.fromkeys(row["timeline"]), key=published)
        if row["timeline"]:
            row["first_published"] = state["materials"][row["timeline"][0]].get("published")
    return roots, rows


_CORRECTIONS = {"撤回", "更正", "correction", "withdrawal"}
_SECONDARY = {
    "转发",
    "搬运",
    "翻译",
    "转载",
    "转述",
    "repost",
    "translation",
    "retweet",
    "匿名",
    "摘要",
    "rumour",
}
_LIMITED = {"标题", "摘要", "受限", "登录页", "未确认", "评论数", "不可见"}


def _visible(src):
    return (
        isinstance(src, dict)
        and src.get("visibility") not in _LIMITED
        and not src.get("withdrawn")
        and not src.get("future")
        and all(isinstance(src.get(k), str) and src[k].strip() for k in ("text", "url"))
    )


def _eligible(src):
    if not _visible(src) or src.get("kind") in _SECONDARY | _CORRECTIONS:
        return False
    if src.get("role") not in {"官方", "当事人", "报道", "实测", "用户", "采访", "作者"}:
        return False
    if not all(str(src.get(k) or "").strip() for k in ("locator", "author")):
        return False
    stamp = src.get("published")
    if not stamp and src.get("role") == "官方" and src.get("updated_label"):
        stamp = src.get("checked")
    if not stamp:
        return False
    _instant(stamp)
    url = _url(src["url"])
    if src.get("kind") not in {"回复", "reply"}:
        return True
    parent = src.get("parent")
    return (
        _visible(parent)
        and src.get("parent_id")
        and str(parent.get("id")) == str(src["parent_id"]) != str(src.get("native_id"))
        and _url(parent["url"]) != url
        and (not src.get("parent_url") or _url(src["parent_url"]) == _url(parent["url"]))
    )


def _novel(src, chain):
    url, origin = src["canonical"], src["origin"]
    for old in chain:
        if not _eligible(old) or (url == origin and old["canonical"] != origin):
            continue
        if src["text"].strip() == old["text"].strip() or url != old["canonical"]:
            return False
        if not (
            src.get("published")
            and old.get("published")
            and _instant(src["published"]) > _instant(old["published"])
        ):
            return False
    return True


def assess(state, card, at):
    """Check evidence increments only. The pitch, reporting and review decisions remain separate."""
    if not card.get("sources"):
        raise ValueError("缺少来源")
    roots, rows = event_index(state)
    follow = card.get("follow")
    if follow and follow not in roots:
        raise ValueError("追踪事件不存在")
    fields = [card.get(k) for k in ("subject", "object", "action", "edition", "region", "occurred")]
    if not all(fields):
        fields.append(_url(card["sources"][0]["url"]))
    key = follow or "E" + event_key(fields)
    root = roots.get(key, key)
    event = rows.get(root, {})
    chains = defaultdict(list)
    for url, ids in event.get("origins", {}).items():
        chains[url].extend(state["materials"][mid] for mid in ids)
    new, changes = [], []
    for pos, src in enumerate(card["sources"]):
        url = _url(src["url"])
        origin = _url(src.get("origin") or url)
        if src.get("future") or (src.get("published") and _instant(src["published"]) > _instant(at)):
            continue
        if src.get("kind") in _CORRECTIONS or src.get("withdrawn"):
            changes.append(pos)
        item = dict(src, canonical=url, origin=origin)
        if _eligible(item) and _novel(item, chains[origin]):
            new.append(pos)
        chains[origin].append(item)
    if changes or event.get("recheck"):
        decision = "recheck"
    elif not new:
        decision = "duplicate" if event else "insufficient"
    elif event.get("angles") and not (
        follow and isinstance(card.get("changed_conclusion"), str) and card["changed_conclusion"].strip()
    ):
        decision = "unchanged"
    else:
        decision = "follow_up" if event else "new"
    return {
        "event": root,
        "decision": decision,
        "new": new,
        "changes": changes,
        "members": event.get("members", []),
        "watch": event.get("watch"),
    }


FIELDS = {"title", "opening", "ending", "order", "cut", "wording", "body", "image_position"}


def preferences(genre, decisions, article_id=None, *, version=None):
    """Only explicit instructions apply. Article notes stay on their exact version."""
    active = {}
    for row in decisions:
        if row.get("genre") != genre:
            continue
        op = row["op"]
        if op == "article":
            if article_id is None or row["id"] != article_id or row.get("version") != version:
                continue
        elif op != "directive":
            continue
        key = op, row["field"]
        if row["value"] is None:
            active.pop(key, None)
        else:
            active[key] = dict(
                field=row["field"],
                value=row["value"],
                status=op,
                explicitlyShared=row.get("explicitlyShared") is True,
            )
    return list(active.values())
