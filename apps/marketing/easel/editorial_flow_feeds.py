# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Anonymous access to a finite, operator-selected catalog of public editorial subscriptions."""

from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256
from html.parser import HTMLParser
import ipaddress
import re
import socket
import time
from urllib.parse import urlsplit
from uuid import uuid4
from xml.etree import ElementTree as ET

import httpx
from fastapi import HTTPException

from .editorial_archive_rules import _url
from .editorial_flow_runtime import digest, home, now, owner, policy
from .file_lock import FileLock
from .harnesses.base import HarnessError
from .harnesses.store import read_json, write_json
from .recovery_fence import running_writer, require_dispatch
from .skills_flow.graph import bounded, require
from .skills_flow.service import load
from .trends.protocol import CollectorError, MAX_BYTES, web_url
from .trends.rss import ATOM, DC, RDF, RSS1, parse_feed


# Optional public RSS sources. Each feed still requires a scoped operator grant.
_PRESETS = {
    "C001": ("Python News", "https://blog.python.org/feeds/posts/default", "官方"),
    "C002": ("W3C News", "https://www.w3.org/news/feed/", "官方"),
}


def definition(code):
    name, url, role = _PRESETS[code]
    base = dict(
        code=code,
        name=name,
        url=url,
        author=name,
        role=role,
        kind="公开订阅",
    )
    return dict(base, version=digest([1, base]))


def frozen(key):
    if not key.startswith("public-"):
        return None
    match = re.fullmatch(r"public-(C[0-9]{3})-([a-f0-9]{12})-([a-f0-9]{16})", key)
    if not match or match[1] not in _PRESETS:
        raise ValueError("订阅编号不在公开来源目录")
    entry = definition(match[1])
    if entry["version"][:12] != match[2]:
        raise ValueError("订阅定义发生变化，请重新授权并保存流程")
    return entry


def _active(ctx, key):
    grant = policy(ctx).get("feeds", {}).get(key)
    require(grant and grant.get("enabled") is True, "订阅没有授权或已撤销", 403)
    preset = frozen(key)
    if preset:
        require(all(grant.get(k) == v for k, v in preset.items()), "订阅与授权版本不符", 403)
    return grant


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.rsplit(":", 1)[-1]
        if tag in {"style", "script", "iframe", "object", "noscript", "template", "svg", "form"}:
            self.hidden.append(tag)
        elif tag in {"br", "p", "li", "section", "div", "h1", "h2", "h3", "blockquote"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden and tag.rsplit(":", 1)[-1] == self.hidden[-1]:
            self.hidden.pop()

    def handle_data(self, value):
        if not self.hidden:
            self.parts.append(value)


def _text(node):
    if node is None:
        return ""
    parser = _Text()
    parser.feed((node.text or "") + "".join(ET.tostring(c, encoding="unicode") for c in node))
    parser.close()
    return " ".join("".join(parser.parts).split())


def _public_bytes(url):
    parts = urlsplit(web_url(url))
    if parts.scheme != "https" or parts.port not in (None, 443) or parts.query or parts.fragment:
        raise ValueError("需要固定的公开 HTTPS 订阅")
    return _pinned_bytes(url, accept="application/rss+xml, application/atom+xml, application/xml, text/xml")


def _pinned_bytes(url, *, accept):
    """Resolve the selected catalog entry once and pin the checked address."""
    parts = urlsplit(web_url(url))
    if parts.scheme != "https" or parts.port not in (None, 443) or parts.fragment:
        raise ValueError("需要固定的公开 HTTPS 订阅")
    host = parts.hostname
    deadline = time.monotonic() + 12
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
    if not ips or any(
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or isinstance(ip, ipaddress.IPv6Address)
        and (ip.ipv4_mapped or ip.sixtofour or ip.teredo)
        for ip in ips
    ):
        raise ValueError("解析到了非公开地址，已停止读取")
    # Resolve once. The connection uses the checked address, while TLS authenticates the catalog hostname.
    target = httpx.URL(url).copy_with(host=str(next((ip for ip in ips if ip.version == 4), ips[0])))
    headers = {
        "Host": host,
        "Accept": accept,
        "Accept-Encoding": "identity",
    }
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as client:
        with client.stream("GET", target, headers=headers, extensions={"sni_hostname": host}) as response:
            if response.is_redirect:
                raise ValueError("来源要求跳转，已停止读取")
            if response.status_code in (401, 403, 407, 429):
                raise ValueError(f"来源要求登录、验证或已限流（HTTP {response.status_code}），已停止读取")
            if response.status_code != 200:
                raise ValueError(f"来源返回 HTTP {response.status_code}，未取得订阅")
            if "html" in response.headers.get("content-type", "").lower():
                raise ValueError("收到网页或登录页，未取得公开订阅")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError("订阅压缩格式暂不支持")
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > MAX_BYTES:
                    raise ValueError("订阅超过读取上限，保留原有进度")
                if time.monotonic() > deadline:
                    raise ValueError("订阅读取超时，保留原有进度")
                data.extend(chunk)
            return bytes(data)


def parse(raw, source, key, checked):
    """Use the shared XML safety, link and date checks. Enrich only matching entries."""
    rows = parse_feed(raw, source["url"])["items"]
    root = ET.fromstring(raw)
    atom = root.tag == f"{{{ATOM}}}feed"
    rdf = root.tag == f"{{{RDF}}}RDF"
    prefix = f"{{{ATOM}}}" if atom else f"{{{RSS1}}}" if rdf else ""
    entries = (
        root.findall(prefix + "entry")
        if atom
        else root.findall(prefix + "item")
        if rdf
        else root.findall("channel/item")
    )
    # Match by collector identity, not ordinal. The collector removes duplicate IDs and untitled rows.
    found = {}
    from urllib.parse import urljoin
    from .trends.rss import XML_BASE

    base = urljoin(source["url"], root.get(XML_BASE, ""))
    if not atom and not rdf:
        base = urljoin(base, root.find("channel").get(XML_BASE, ""))
    for entry in entries:
        if not _text(entry.find(prefix + "title")):
            continue
        base_url = urljoin(base, entry.get(XML_BASE, ""))
        if atom:
            identifier = _text(entry.find(prefix + "id"))
            link = next(
                (
                    n
                    for n in entry.findall(prefix + "link")
                    if n.get("rel", "alternate") == "alternate" and n.get("href")
                ),
                None,
            )
            url = (
                urljoin(urljoin(base_url, link.get(XML_BASE, "")), link.get("href"))
                if link is not None
                else ""
            )
        else:
            identifier = _text(entry.find("guid")) or entry.get(f"{{{RDF}}}about", "")
            url = urljoin(base_url, _text(entry.find(prefix + "link")) or identifier)
        found.setdefault(identifier or sha256(url.encode()).hexdigest()[:24], entry)
    candidates = []
    gaps = []
    seen = set()
    duplicate_count = len(entries) - len(found)
    if duplicate_count > 0:
        gaps.append(f"{duplicate_count} 条重复或无标题记录已略过")
    if len(found) > len(rows):
        gaps.append("订阅超出条数上限，未覆盖全部条目")
    for row in rows:
        entry = found.get(row["id"])
        if entry is None or not row["url"]:
            gaps.append("缺少可核对的原文链接")
            continue
        url = _url(row["url"])
        target = urlsplit(url)
        if (
            target.scheme != "https"
            or target.hostname != urlsplit(source["url"]).hostname
            or target.port not in (None, 443)
            or re.search(r"(?i)(?:signature|auth|pass|token|secret|key|session)=", target.query)
        ):
            gaps.append("原链跨站或带有授权参数，已跳过")
            continue
        if url in seen:
            gaps.append("同一原链已合并")
            continue
        seen.add(url)
        if atom:
            content = entry.find(prefix + "content")
            summary = entry.find(prefix + "summary")
            author = entry.find(prefix + "author/" + prefix + "name")
            date = entry.find(prefix + "published")
            updated = entry.find(prefix + "updated")
        else:
            content = entry.find("{http://purl.org/rss/1.0/modules/content/}encoded")
            summary = entry.find(prefix + "description")
            author = entry.find(f"{{{DC}}}creator")
            if author is None:
                author = entry.find("author")
            date = entry.find("pubDate")
            if date is None:
                date = entry.find(f"{{{DC}}}date")
            updated = None
        original = _text(content)
        excerpt = original or _text(summary)
        visibility = "公开订阅原文" if original else ("摘要" if excerpt else "标题")
        publisher = _text(author) or source["author"]
        if not row["published_at"] or not _text(date):
            gaps.append("发布时间或时区缺失，仅保留线索")
            visibility = "未确认"
        if not original:
            gaps.append("仅有摘要或标题，需补可核对的原文")
        if re.search(
            r"(?i)登录后(?:查看|阅读)|验证码|sign in to (?:read|continue)|subscribe to (?:read|continue)",
            excerpt,
        ):
            gaps.append("原文要求登录或订阅，已停止该条")
            continue
        clipped = len(excerpt) > 1200
        if original and clipped and visibility == "公开订阅原文":
            visibility = "公开订阅原文节选"
        source_row = dict(
            url=url,
            title=_text(entry.find(prefix + "title"))[:300],
            author=publisher[:150],
            published=row["published_at"] if _text(date) and row["published_at"] else "",
            role=source["role"],
            visibility=visibility,
            text=excerpt[:1200],
            locator=("Atom content" if atom else "RSS content:encoded")
            if original
            else ("订阅摘要" if excerpt else "订阅标题"),
            sourceKey=key,
            discovered=checked,
        )
        try:
            bounded(source_row, 8192)
        except HTTPException:
            gaps.append("条目含敏感字段或过长，已跳过")
            continue
        candidates.append(
            dict(
                source=source_row,
                id=digest([url, source_row["published"], excerpt]),
                ready=visibility.startswith("公开订阅原文"),
                originalTime=_text(date)[:96],
                updated=_text(updated)[:96],
                clipped=clipped,
            )
        )
        if len(candidates) == 30:
            if len(rows) > len(candidates):
                gaps.append("仅展示前 30 条，请核对未覆盖范围")
            break
    if not candidates:
        gaps.append("未读到可定位的公开条目")
    return candidates, list(dict.fromkeys(gaps))


def _folder(ctx):
    return home(ctx) / "feed-checks"


def _read(ctx, key, receipt):
    require(isinstance(receipt, str) and re.fullmatch("[0-9a-f]{64}", receipt), "查新编号无效")
    path = _folder(ctx) / (receipt + ".json")
    require(not path.is_symlink() and not path.parent.is_symlink(), "查新记录路径异常", 409)
    record = read_json(path)
    if not record:
        return None
    payload = record["data"]
    require(
        record["sha256"] == digest(payload) and payload["key"] == key and payload["receipt"] == receipt,
        "原查新记录已变化，请重新读取",
        409,
    )
    return payload


def _freeze_row(row, key, receipt, version):
    return dict(
        row["source"],
        feedProof={"sourceKey": key, "receipt": receipt, "entry": row["id"], "version": version},
    )


def verify_source(ctx, source):
    proof = source.get("feedProof")
    if not proof:
        return
    require(isinstance(proof, dict) and isinstance(proof.get("sourceKey"), str), "订阅记录无法验证", 409)
    key = proof["sourceKey"]
    grant = _active(ctx, key)
    data = _read(ctx, key, proof.get("receipt"))
    require(data and proof.get("version") == grant.get("version") == data["version"], "原查新版本不可用", 409)
    row = next((r for r in data["rows"] if r["id"] == proof.get("entry")), None)
    require(
        row
        and set(source).issubset(set(row["source"]) | {"feedProof", "canonical", "origin", "outsideWindow"})
        and source.get("origin", source.get("url")) == source.get("url")
        and all(source.get(k) == v for k, v in row["source"].items() if k != "discovered"),
        "订阅原文或来源归属已变更，请重新选取，补证请另加来源",
        409,
    )


def check(ctx, key, request_id):
    grant = _active(ctx, key)
    preset = frozen(key)
    receipt = digest([owner(ctx), key, request_id])
    path = _folder(ctx) / (receipt + ".json")
    with FileLock(path.with_suffix(".lock")):
        existing = _read(ctx, key, receipt)
        if existing:
            return existing
        ctx["guard"]()
        require_dispatch(ctx["app"].OPERATING_ACCOUNTS.root)
        require(_active(ctx, key) == grant, "读取前来源已变化", 409)
        checked = now()
        rows = []
        response_hash = None
        try:
            data = _public_bytes(grant["url"])
            response_hash = sha256(data).hexdigest()
            rows, gaps = parse(data, grant, key, checked)
        except (httpx.TimeoutException, TimeoutError):
            gaps = ["读取订阅超时，未推进进度"]
        except (OSError, httpx.HTTPError):
            gaps = ["无法建立公开连接，请核对来源和网络"]
        except CollectorError as exc:
            gaps = [
                "订阅超过安全读取上限"
                if exc.code == "output_too_large"
                else "未取得有效 RSS 或 Atom，可能是访问限制或格式变化"
            ]
        except (ET.ParseError, LookupError, TypeError):
            gaps = ["订阅条目结构不完整，请核对来源"]
        except ValueError as exc:
            fixed = {
                "需要固定的公开 HTTPS 订阅",
                "解析到了非公开地址，已停止读取",
                "来源要求跳转，已停止读取",
                "收到网页或登录页，未取得公开订阅",
                "订阅压缩格式暂不支持",
                "订阅超过读取上限，保留原有进度",
                "订阅读取超时，保留原有进度",
            }
            gaps = [
                str(exc)
                if str(exc) in fixed or str(exc).startswith(("来源要求登录", "来源返回 HTTP"))
                else "无法解析订阅地址或条目"
            ]
        ctx["guard"]()
        require(_active(ctx, key) == grant, "读取期间来源已变化，本次未采用", 409)
        version = grant.get("version") or digest(grant)
        result = dict(
            receipt=receipt,
            key=key,
            version=version,
            checkedAt=checked,
            sha256=response_hash,
            rows=rows,
            gaps=gaps,
            sourceUrl=grant["url"] if preset else "",
        )
        bounded(result, 384 * 1024)
        write_json(path, dict(data=result, sha256=digest(result)))
        return result


def for_run(ctx, key):
    data = check(ctx, key, ctx["actionId"])
    rows = [
        _freeze_row(row, key, data["receipt"], data["version"]) if frozen(key) else row["source"]
        for row in data["rows"]
    ]
    return rows, list(data["gaps"])


def _scope(service, account, flow_id):
    from .editorial_flow_access import _ctx

    ctx = _ctx(service, account, flow_id)
    with service.db() as db:
        revision = load(db, account, "flow", flow_id)["revision"]

    def guard():
        require(service.account(account) == ctx["bindingGeneration"], "账号绑定已变化", 403)
        with service.db() as db:
            require(
                load(db, account, "flow", flow_id)["revision"] == revision,
                "流程已更新，请核对当前版本",
                409,
            )

    ctx.update(guard=guard, flowRevision=revision)
    return ctx


def _latest(ctx, access, key, source):
    """Only workbench requests have a user confirmation and a matching flow revision."""
    if not key:
        return None, None
    grant = access["feeds"][key]
    if not all(grant.get(k) == v for k, v in source.items()):
        return {"state": "outdated"}, None
    # The original journal recorded a digest of the command before dispatch. Rebuild that
    # command for old receipts as well. Do not trust a client-supplied receipt or filename.
    events = access.get("feedRequests", {})
    rid = next((rid for rid, entry in reversed(events.items()) if entry.get("key") == key), None)
    if not rid:
        return None, None
    event = events[rid]
    command = dict(
        flowId=ctx["flowId"],
        flowRevision=ctx["flowRevision"],
        generation=ctx["bindingGeneration"],
        action="check",
        code=source["code"],
        requestId=rid,
        confirmed=True,
    )
    if "revision" in event:
        revisions = [event["revision"]]
    else:
        # Pre-upgrade journal records do not carry the grant counter explicitly.
        revisions = {access["feedRevision"]} | {
            row["result"]["revision"] for row in events.values() if "revision" in row.get("result", {})
        }
    if not any(event["digest"] == digest(dict(command, revision=r)) for r in revisions):
        return {"state": "outdated"}, None
    receipt = digest([owner(ctx), key, rid])
    try:
        data = _read(ctx, key, receipt)
        if not data or data["version"] != source["version"] or data["sourceUrl"] != source["url"]:
            return {"state": "unavailable"}, None
        age = datetime.fromisoformat(now()) - datetime.fromisoformat(data["checkedAt"])
        state = "stale" if age >= timedelta(days=1) or age < timedelta(0) else "current"
        return dict(
            state=state,
            checkedAt=data["checkedAt"],
            receipt=receipt,
            count=len(data["rows"]),
            gapCount=len(data["gaps"]),
        ), data
    except (ValueError, OSError, KeyError, TypeError, HTTPException, HarnessError):
        return {"state": "unavailable"}, None


def _still_active(ctx, access):
    ctx["guard"]()
    current = policy(ctx)
    require(
        current.get("feedRevision", 0) == access.get("feedRevision", 0)
        and current.get("feeds", {}) == access.get("feeds", {})
        and current.get("feedRequests", {}) == access.get("feedRequests", {}),
        "来源或查新记录已更新，请刷新来源状态",
        409,
    )


def _restore(ctx, code, receipt, revision):
    access = policy(ctx)
    require(access.get("feedRevision", 0) == revision, "来源授权已更新，请刷新", 409)
    key = next(
        (
            k
            for k, entry in access.get("feeds", {}).items()
            if k.startswith("public-") and entry.get("enabled") is True and entry.get("code") == code
        ),
        None,
    )
    require(key, "请先启用当前账号和工作流的来源", 403)
    _active(ctx, key)
    summary, data = _latest(ctx, access, key, definition(code))
    require(data and summary["receipt"] == receipt, "上次查新不可用或已更新，请刷新来源状态", 409)
    result = dict(_project(ctx, data), last=summary)
    _still_active(ctx, access)
    return result


def catalog(service, account, flow_id):
    ctx = _scope(service, account, flow_id)
    access = policy(ctx)
    entries = []
    for code in _PRESETS:
        source = definition(code)
        key = next(
            (
                k
                for k, row in access.get("feeds", {}).items()
                if row.get("enabled") is True and row.get("code") == code and k.startswith("public-")
            ),
            "",
        )
        last, _ = _latest(ctx, access, key, source)
        entries.append(dict(source, key=key, enabled=bool(key), last=last))
    manual = []
    _still_active(ctx, access)
    return dict(
        items=entries,
        manual=manual,
        flowRevision=ctx["flowRevision"],
        revision=access.get("feedRevision", 0),
        owner=owner(ctx),
    )


class _Article(_Text):
    """Only take visible paragraphs in one article, never navigation or an entire page."""

    def __init__(self):
        super().__init__()
        self.articles = 0
        self.inside = self.paragraph = self.restricted = False

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag in {"aside", "nav", "footer", "header"}:
            self.hidden.append(tag)
        if tag == "article" and not self.hidden:
            self.articles += 1
            self.inside = True
        if tag == "p" and self.inside and not self.hidden:
            self.paragraph = True
        if tag == "input" and dict(attrs).get("type") == "password":
            self.restricted = True

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "article":
            self.inside = False
        if tag in ("article", "p"):
            self.paragraph = False

    def handle_data(self, value):
        if self.paragraph:
            super().handle_data(value)


def _extract(raw):
    page = raw.decode("utf-8")
    parser = _Article()
    parser.feed(page)
    parser.close()
    text = " ".join("".join(parser.parts).split())
    if parser.restricted or re.search(
        r"(?i)登录后(?:查看|阅读)|验证码|sign in to (?:read|continue)|subscribe to (?:read|continue)", page
    ):
        raise PermissionError
    if parser.articles != 1 or parser.inside or not text:
        raise ValueError
    return text


def _article_path(ctx, receipt, entry):
    return _folder(ctx) / ("article-" + digest([receipt, entry]) + ".json")


def _article_state(path):
    require(not path.is_symlink() and not path.parent.is_symlink(), "原文归档路径异常", 409)
    record = read_json(path)
    if not record:
        return {}
    require(record.get("sha256") == digest(record.get("data")), "原文记录已变化", 409)
    return record["data"]


def _article(ctx, body):
    access = policy(ctx)
    receipt, entry, rid = body["receipt"], body["entry"], body["requestId"]
    latest = _restore(ctx, body["code"], receipt, body["revision"])
    row = next((r for r in latest["rows"] if r["id"] == entry), None)
    require(row, "请从本次订阅结果选择原链", 409)
    key = latest["key"]
    url = row["source"]["url"]
    target = urlsplit(url)
    require(
        target.hostname == urlsplit(definition(body["code"])["url"]).hostname
        and not (target.username or target.password or target.query or target.fragment),
        "仅支持不带参数的同站公开原链",
    )
    path = _article_path(ctx, receipt, entry)
    with FileLock(path.with_suffix(".lock")):
        _still_active(ctx, access)
        state = _article_state(path)
        attempts = state.get("attempts", [])
        if rid in attempts or state.get("archivedAt"):
            return _restore(ctx, body["code"], receipt, body["revision"])
        require(len(attempts) < 50, "此条尝试次数已达上限，请重新查新", 409)
        state.update(attempts=[*attempts, rid], checkedAt=now(), gap="")

        def save():
            _still_active(ctx, access)
            write_json(path, dict(data=state, sha256=digest(state)))

        if not state.get("pending"):
            require_dispatch(ctx["app"].OPERATING_ACCOUNTS.root)
            state.update(stage="取得", fetchedAt=None)
            try:
                raw = _pinned_bytes(url, accept="text/html", allow_html=True)
                state.update(stage="解析", fetchedAt=now(), sha256=sha256(raw).hexdigest())
                text = _extract(raw)
                source = dict(
                    row["source"],
                    text=text[:1200],
                    locator="原页面 article 段落",
                    visibility=("公开网页节选" if len(text) > 1200 else "公开网页原文")
                    if row["source"]["published"]
                    else "未确认",
                )
                source.pop("feedProof")
                bounded(source, 8192)
                state.update(
                    stage="归档",
                    parsedAt=now(),
                    pending=dict(
                        source=source, id=entry, clipped=len(text) > 1200, ready=bool(source["published"])
                    ),
                )
            except PermissionError:
                state["gap"] = "页面要求登录或订阅，保留原链，请补充获准材料"
            except (OSError, httpx.HTTPError, TimeoutError):
                state["gap"] = "网络读取失败，请稍后重试"
            except (ValueError, HTTPException, AssertionError):
                state["gap"] = (
                    "未能确认单篇公开正文，请核对页面格式"
                    if state["fetchedAt"]
                    else "页面访问受限或不支持，保留原链"
                )
            save()
        if state.get("pending"):
            original = digest([receipt, entry, state["sha256"]])
            data = dict(
                receipt=original,
                key=key,
                version=latest["version"],
                checkedAt=state["fetchedAt"],
                sha256=state["sha256"],
                rows=[state["pending"]],
                gaps=[],
                sourceUrl=url,
            )
            try:
                _still_active(ctx, access)
                write_json(_folder(ctx) / (original + ".json"), dict(data=data, sha256=digest(data)))
            except OSError:
                state["gap"] = "原文归档失败，重试将使用已解析的内容"
            else:
                state.pop("pending")
                state.update(stage="已归档", archivedAt=now(), original=original)
            save()
    return _restore(ctx, body["code"], receipt, body["revision"])


def _project(ctx, record):
    prior = read_json(home(ctx) / "delivery.json").get("events", {})
    history = {
        s["origin"]: (event, s)
        for event, group in prior.items()
        for v in group["versions"]
        for s in v["sources"]
    }
    items = []
    for row in record["rows"]:
        source = _freeze_row(row, record["key"], record["receipt"], record["version"])
        state = _article_state(_article_path(ctx, record["receipt"], row["id"]))
        if state.get("original"):
            article = _read(ctx, record["key"], state["original"])
            require(article and article["rows"][0]["id"] == row["id"], "原文归档缺失，请核对记录", 409)
            row = dict(row, **article["rows"][0])
            source = _freeze_row(row, record["key"], article["receipt"], article["version"])
        if state:
            row = dict(
                row,
                article={k: v for k, v in state.items() if k not in ("pending", "attempts")},
                attemptCount=len(state["attempts"]),
            )
        match = history.get(source["url"])
        status = "candidate" if row["ready"] else "lead"
        if match:
            status = "reported" if match[1]["text"] == source["text"] else "compare"
        items.append(dict(row, source=source, status=status, follow=match[0] if match else None))
    return dict(record, rows=items)


def command(service, account, body):
    bounded(body)
    expected = {
        "flowId",
        "flowRevision",
        "generation",
        "revision",
        "action",
        "code",
        "requestId",
        "confirmed",
    }
    if body.get("action") == "article":
        expected.update(("receipt", "entry"))
    require(set(body) == expected and body.get("confirmed") is True, "请先确认本次公开来源操作")
    code, action, rid = body["code"], body["action"], body["requestId"]
    require(
        isinstance(code, str)
        and code in _PRESETS
        and action in ("enable", "revoke", "check", "readLast", "article")
        and isinstance(rid, str)
        and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", rid),
        "请选择目录中的公开订阅和操作",
    )
    ctx = _scope(service, account, body["flowId"])
    require(
        ctx["bindingGeneration"] == body["generation"] and body["flowRevision"] == ctx["flowRevision"],
        "账号或流程版本发生变化",
        409,
    )
    if action == "article":
        with running_writer(service.root):
            return _article(ctx, body)
    if action == "readLast":
        return _restore(ctx, code, rid, body["revision"])
    path = home(ctx) / "access.json"
    with running_writer(service.root):
        with FileLock(path.with_suffix(".lock")):
            state = policy(ctx)
            receipts = state.setdefault("feedRequests", {})
            if rid in receipts:
                require(receipts[rid]["digest"] == digest(body), "该编号已用于其他来源操作", 409)
                if action != "check":
                    return receipts[rid]["result"]
            require(body["revision"] == state.get("feedRevision", 0), "来源授权已更新，请刷新", 409)
            feeds = state.setdefault("feeds", {})
            key = next(
                (
                    k
                    for k, v in feeds.items()
                    if v.get("enabled") and v.get("code") == code and k.startswith("public-")
                ),
                None,
            )
            source = definition(code)
            if action != "check":
                if action == "enable":
                    require(not key, "此来源已启用", 409)
                    key = f"public-{code}-{source['version'][:12]}-{uuid4().hex[:16]}"
                    feeds[key] = dict(source, enabled=True)
                else:
                    require(key, "此来源未启用", 409)
                    feeds[key]["enabled"] = False
                state.update(owner=owner(ctx), feedRevision=body["revision"] + 1)
                result = dict(key=key, enabled=action == "enable", revision=state["feedRevision"])
                receipts[rid] = dict(result=result, digest=digest(body))
                ctx["guard"]()
                write_json(path, state)
                return result
            require(key, "请先启用当前账号和工作流的来源", 403)
            if rid not in receipts:
                receipts[rid] = dict(digest=digest(body), key=key, revision=body["revision"])
                write_json(path, state)
        record = check(ctx, key, rid)
        result = _project(ctx, record)
        ctx["guard"]()
        _active(ctx, key)
        return result
