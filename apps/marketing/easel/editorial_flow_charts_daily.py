"""Explicit anonymous chart checks, scoped to a live editorial column. Never fetch a story URL."""

from __future__ import annotations

from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
import json
import re
from threading import Event, Lock
from time import monotonic
from urllib.parse import urlsplit

from .manuscript_assessment import public_url

from fastapi import HTTPException
import httpx

from .editorial_flow_desk import _open
from .editorial_flow_feeds import _active, _public_bytes, definition, frozen
from .editorial_flow_requirements import strict
from .editorial_flow_runtime import digest, home, now, owner, policy
from .file_lock import FileLock
from .harnesses.base import HarnessError
from .harnesses.store import read_json, write_json
from .recovery_fence import require_dispatch, running_writer
from .scheduled_effects import offline_enabled
from .skills_flow.graph import bounded, require
from .skills_flow.service import load, version_of
from .trends import tech_daily
from .trends.rss import parse_feed


def _selection(ctx, keys):
    require(
        isinstance(keys, list) and keys,
        "请先在「公开来源」启用订阅，再勾选本次读取的来源",
    )
    codes = []
    for key in keys:
        require(
            isinstance(key, str) and key.startswith("public-"), "请选择已授权的公开订阅"
        )
        try:
            entry = frozen(key)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        _active(ctx, key)
        require(entry["code"] not in codes, "请移除重复的订阅")
        codes.append(entry["code"])
    return codes


def _candidate(row):
    title, url = row["title"], row["url"]
    if (
        len(title) > 500
        or len(url) > 2048
        or not public_url(url)
        or re.fullmatch(r"[0-9.]+", urlsplit(url).hostname.rstrip("."))
        or re.search(
            r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]",
            title + url,
        )
        or re.search(
            r"(?i)(?:signature|auth|password|token|secret|key|session)=",
            urlsplit(url).query,
        )
    ):
        raise ValueError("榜单条目含无效标题或链接")
    result = {k: row[k] for k in ("id", "title", "url", "source", "rank")}
    # Never retain a remote excerpt, image, error body or tracking metadata.
    bounded(result)
    return result


# Share the cap across accounts and late transports that are still unwinding.
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="daily-hot")
_BUDGET = 90


def _failed(key, error):
    return dict(
        id=key,
        label=definition(key)["name"],
        status="error",
        items=[],
        error=error,
        checkedAt=now(),
    )


def _collect(guard, get, codes):
    require(codes, "请至少选择一个公开订阅")
    deadline = monotonic() + _BUDGET
    stopped = Event()
    admission = Lock()

    def read(url):
        with admission:
            if stopped.is_set() or monotonic() >= deadline:
                raise TimeoutError
            try:
                guard()
            except HTTPException:
                stopped.set()
                raise
            except Exception:
                stopped.set()
                raise HTTPException(409, "当前授权发生变化，已停止读取") from None
            if stopped.is_set() or monotonic() >= deadline:
                raise TimeoutError
        return get(url)

    def collect_one(key):
        group = _failed(key, "读取超时")
        try:
            url = definition(key)["url"]
            entries = parse_feed(read(url), url)["items"]
            rows, seen = [], set()
            # Leave space for the merged projection and the previous successful groups.
            remaining = 65536 // len(codes)
            for rank, entry in enumerate(entries, 1):
                link = entry.get("url")
                if not link or link in seen:
                    continue
                try:
                    row = _candidate(
                        dict(entry, source=key, rank=rank, id=digest([key, link])[:20])
                    )
                except (ValueError, HTTPException):
                    continue
                remaining -= len(json.dumps(row).encode())
                if remaining < 0:
                    break
                seen.add(link)
                rows.append(row)
            if not rows:
                raise ValueError
            group.update(
                status="fresh", items=rows, error=None, skipped=len(entries) - len(rows)
            )
        except HTTPException as exc:
            if stopped.is_set() or exc.status_code != 422:
                raise
            group["error"] = "条目含无效或敏感字段"
        except (httpx.TimeoutException, TimeoutError):
            group["error"] = "读取超时"
        except (httpx.HTTPError, OSError):
            group["error"] = "无法建立匿名公开连接"
        except Exception as exc:
            # Source parsers may include parts of an untrusted response in their exceptions.
            group["error"] = (
                "来源要求登录、验证或已限流"
                if str(exc).startswith("来源要求登录")
                else "未取得有效的公开记录，请核对来源或手工补录"
            )
        group["checkedAt"] = now()
        return group if monotonic() < deadline else _failed(key, "读取超时")

    futures = {}
    try:
        for key in codes:
            if stopped.is_set() or monotonic() >= deadline:
                break
            future = futures[key] = _POOL.submit(collect_one, key)
            # Give an immediate denial on the first read a chance to halt the batch.
            if len(futures) == 1:
                wait([future], timeout=min(0.1, max(0, deadline - monotonic())))
        done, _ = wait(
            futures.values(),
            timeout=max(0, deadline - monotonic()),
            return_when=FIRST_EXCEPTION,
        )
        groups = [
            futures[key].result()
            if futures.get(key) in done
            else _failed(key, "读取超时")
            for key in codes
        ]
    finally:
        stopped.set()
        for future in futures.values():
            future.cancel()
    fresh = [row for row in groups if row["status"] == "fresh"]
    return dict(
        version=1,
        column="开放榜单",
        fetched_at=now(),
        sources=groups,
        coverage=dict(
            expected=len(groups), fresh=len(fresh), failed=len(groups) - len(fresh)
        ),
        complete=len(fresh) == len(groups) and not any(row["skipped"] for row in fresh),
        items=tech_daily.rank_items(fresh),
    )


def _scope(service, account, body):
    try:
        ctx, vault = _open(service, account, body["flowId"])
    except LookupError:
        raise HTTPException(409, "本机归档缺失，请重新核对快照") from None
    require(
        service.accounts.get(account)["platform"] == "wechat-oa",
        "请选择公众号经营账号",
        403,
    )
    require(
        all(
            body[k] == ctx[k]
            for k in ("bindingGeneration", "flowRevision", "grantRevision", "snapshot")
        ),
        "账号、工作流或归档授权已变化，请刷新",
        409,
    )
    with service.db() as db:
        flow = load(db, account, "flow", ctx["flowId"])
        active = version_of(flow, flow["activeVersion"])
        service.verify(db, account, active)
    require(
        flow["revision"] == ctx["flowRevision"]
        and active["version"] == body["version"],
        "请核对当前启用的流程版本",
        409,
    )
    require(
        any(
            pin["kind"] == "editorial.collect"
            and strict(pin["config"])
            and pin["config"]["mode"] == "full"
            and pin["frozen"].get("snapshot") == ctx["snapshot"]
            for pin in active["nodes"].values()
        )
        and vault.columns(ctx["snapshot"])["enabled"],
        "请授权插件快照并启用完整采编流程",
        403,
    )
    return ctx


def _load(path):
    require(not path.is_symlink(), "本机榜单记录路径异常", 409)
    if not path.exists():
        return None
    try:
        saved = read_json(path)
    except HarnessError:
        raise HTTPException(409, "本机榜单记录损坏，请核对原操作") from None
    data = saved.get("data")
    require(
        isinstance(data, dict) and saved.get("sha256") == digest(data),
        "榜单记录已变化，请核对原操作",
        409,
    )
    return data


def command(service, account, body):
    bounded(body, 4096)
    fields = {
        "flowId",
        "flowRevision",
        "bindingGeneration",
        "grantRevision",
        "snapshot",
        "version",
        "action",
    }
    check = body.get("action") == "check"
    lookup = body.get("action") == "readRequest"
    if check or lookup:
        fields.add("requestId")
    if check:
        fields.update({"confirmed", "sourceKeys"})
        require(body.get("sourceKeys"), "请启用并勾选本次要读取的公开订阅")
    require(
        body.get("action") in ("readLast", "readRequest", "check")
        and set(body) == fields
        and all(
            type(body[k]) is int
            for k in ("bindingGeneration", "grantRevision", "flowRevision", "version")
        ),
        "请核对榜单操作和版本",
    )
    if check or lookup:
        require(
            (lookup or body["confirmed"] is True)
            and isinstance(body["requestId"], str)
            and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", body["requestId"]),
            "请确认本次匿名读取",
        )
    ctx = _scope(service, account, body)
    directory = home(ctx) / "daily-charts"
    require(not directory.is_symlink(), "榜单目录异常", 409)
    scope = dict(
        owner(ctx),
        snapshot=ctx["snapshot"],
        grantRevision=ctx["grantRevision"],
        version=body["version"],
    )
    latest = directory / (digest(scope) + ".latest")
    with running_writer(service.root), FileLock(directory / "read.lock"):
        _scope(service, account, body)
        if body["action"] == "readLast":
            return _latest(scope, latest)
        receipt = digest([owner(ctx), body["requestId"]])
        path = directory / (receipt + ".json")
        previous = _load(path)
        if previous is not None:
            original = dict(body, action="check", confirmed=True)
            if lookup and "sourceKeys" in previous:
                original["sourceKeys"] = previous["sourceKeys"]
            require(
                previous.get("scope") == scope
                and previous.get("receipt") == receipt
                and previous.get("requestHash") == digest(original),
                "该编号已用于其他榜单请求",
                409,
            )
            return previous
        require(check, "未查到原请求，请按原编号重试", 404)
        return _execute(service, body, ctx, scope, latest, receipt)


def _latest(scope, latest):
    pointer = _load(latest)
    require(
        pointer and pointer.get("scope") == scope, "该启用版本暂无本机榜单记录", 404
    )
    receipt = pointer.get("receipt")
    require(
        isinstance(receipt, str) and re.fullmatch("[a-f0-9]{64}", receipt),
        "本机榜单编号无效",
        409,
    )
    previous = _load(latest.with_name(receipt + ".json"))
    require(
        previous
        and previous.get("scope") == scope
        and previous.get("receipt") == receipt,
        "本机榜单原件缺失或归属异常，请核对原操作",
        409,
    )
    return previous


def _execute(service, body, ctx, scope, latest, receipt):
    account = ctx["accountId"]
    codes = _selection(ctx, body["sourceKeys"])
    path = latest.with_name(receipt + ".json")

    def guard():
        require(not offline_enabled(), "当前处于离线演练模式，请导入本地快照", 403)
        require_dispatch(service.root)
        require(service.account(account) == ctx["bindingGeneration"], "账号已切换", 403)
        _selection(ctx, body["sourceKeys"])
        access = policy(ctx)
        require(
            access.get("revision", 0) == ctx["grantRevision"]
            and access.get("snapshots") == [ctx["snapshot"]],
            "归档授权已变化，已停止读取",
            403,
        )
        with service.db() as db:
            require(
                load(db, account, "flow", ctx["flowId"])["revision"]
                == ctx["flowRevision"],
                "工作流已更改，已停止读取",
                409,
            )

    # Carry forward at most one successful group per source. Historical rows
    # never enter this request's coverage, ranking, or selectable story list.
    history = {}
    if latest.exists() or latest.is_symlink():
        last = _latest(scope, latest)
        for group in [*last.get("history", []), *last["snapshot"]["sources"]]:
            if group["status"] == "fresh" and group["id"] in codes:
                history[group["id"]] = group
    snapshot = _collect(guard, _public_bytes, codes)
    guard()
    _scope(service, account, body)
    result = dict(
        scope=scope,
        receipt=receipt,
        requestHash=digest(body),
        sourceKeys=body["sourceKeys"],
        snapshot=snapshot,
        history=[
            history[g["id"]]
            for g in snapshot["sources"]
            if g["status"] == "error" and g["id"] in history
        ],
    )
    bounded(result)
    write_json(path, dict(data=result, sha256=digest(result)))
    pointer = dict(scope=scope, receipt=receipt)
    write_json(latest, dict(data=pointer, sha256=digest(pointer)))
    return result
