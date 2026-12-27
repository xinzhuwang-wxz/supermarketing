"""MP article UV is a platform-filtered number, separate from interval view counts."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import account_auth
from .dispatch_authority import has_table, readonly
from .feedback_observations import checksum, now
from .file_lock import FileLock
from .feedback_inbox import policy
from .recovery_fence import running_writer

ZONE = ZoneInfo("Asia/Shanghai")
MAX_PAGES = 5
TIMEOUT = 120
REUSE_SECONDS = 60
ERRORS = {
    "profile": "缺少本代公众号登录资料，请在账号中心重新登录。",
    "busy": "本号后台正在使用中，请稍后查询。",
    "session": "公众号登录已失效，请在账号中心重新登录。",
    "identity": "平台主体与当前绑定不符，未保存读数。",
    "recheck": "读取后无法确认平台主体，未保存读数。",
    "not_found": "所选日期未找到本篇报表，可扩大查询范围。",
    "page_limit": "已到 5 页查询上限，仍未定位本篇报表。",
    "ambiguous": "报表中作品匹配不唯一，请核对发表记录。",
    "title": "报表标题与原稿不同，请重新核实作品。",
    "metrics": "报表未提供有效的阅读人数。",
    "window": "平台返回的统计日期与请求不一致。",
    "timeout": "查询超时，未取得可验证的结果。",
    "runner": "未取得可核实的公众号报表，请检查后台会话与统计权限。",
}


def dates(days):
    today = datetime.now(ZONE).date()
    return (today - timedelta(days=days)).isoformat(), (today - timedelta(days=1)).isoformat()


def publication(directory, account, generation, pid):
    with readonly(directory.root / "signals.sqlite3") as db:
        row = has_table(db, "feedback_operation_publication") and db.execute(
            "SELECT body FROM feedback_operation_publication WHERE account=? AND id=?", (account, pid)
        ).fetchone()
    item = json.loads(row[0]) if row else {}
    if (item.get("accountId") != account or item.get("publicationId") != pid or item.get("platform") != "wechat-oa"
            or item.get("source") != "import" or item.get("platformVerification") != "verified"):
        raise HTTPException(404, "本号未关联此公众号发表作品")
    # A fresh, explicitly associated readback can point to an earlier immutable publication.
    with directory.db() as db:
        receipt = has_table(db, "feedback_inbox") and db.execute(
            "SELECT body,digest,result FROM feedback_inbox WHERE account=? AND generation=? "
            "AND producer='publication-receipt' AND event=? AND status='done'",
            (account, generation, item["operationId"]),
        ).fetchone()
    if (not receipt or checksum(json.loads(receipt["body"])) != receipt["digest"]
            or json.loads(receipt["result"]).get("publicationId") != pid):
        raise HTTPException(409, "请在当前绑定下重新核实并关联这篇公众号作品")
    return item


def runner(script, context, fingerprint, pub, start, end):
    with account_auth.binding_scope(context):
        env = account_auth.runner_env({k: os.environ[k] for k in (
            "PATH", "PLAYWRIGHT_BROWSERS_PATH", "SYSTEMROOT", "TEMP", "TMPDIR", "LANG"
        ) if k in os.environ})
    home = context.directory / "home"
    profile = home / ".easel-browser-profiles"
    if profile.resolve() != profile or Path(env["HOME"]) != home or not profile.is_dir():
        return "profile"
    data = dict(profileBase=str(profile), fingerprint=fingerprint, workId=pub["platformWorkId"],
                titleDigest=sha256(pub["actualTitle"].encode()).hexdigest(), start=start, end=end)
    try:
        process = subprocess.run([sys.executable, str(script)], input=json.dumps(data), text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, timeout=TIMEOUT)
        raw = process.stdout.strip()
        if process.returncode or len(raw) > 8192:
            return "runner"
        return raw if raw in ERRORS else json.loads(raw)
    except subprocess.TimeoutExpired:
        return "timeout"
    except (OSError, ValueError):
        return "runner"


def validate(result, pub, start, end):
    if not isinstance(result, dict):
        raise HTTPException(409, ERRORS.get(result, ERRORS["runner"]) if isinstance(result, str) else ERRORS["runner"])
    try:
        if (result["status"] != "observed" or result["workId"] != pub["platformWorkId"]
                or result["titleMatched"] is not True or result["source"] != "get_article_list"
                or result["timezone"] != "Asia/Shanghai" or result["reportingComplete"] is not None
                or result["lastDayCovered"] is not None or (result["start"], result["end"]) != (start, end)
                or type(result["pages"]) is not int or not 1 <= result["pages"] <= MAX_PAGES
                or type(result["total_read_uv"]) is not int or not 0 <= result["total_read_uv"] <= 10**15):
            raise ValueError
        for key, expected in (("begin_timestamp", start), ("end_timestamp", end)):
            if type(result[key]) is not int or datetime.fromtimestamp(result[key], ZONE).date().isoformat() != expected:
                raise ValueError
        if result["begin_timestamp"] > result["end_timestamp"]:
            raise ValueError
        ref = datetime.strptime(result["ref_date"], "%Y/%m/%d").date()
        if ref != datetime.fromisoformat(pub["publishedAt"]).astimezone(ZONE).date():
            raise HTTPException(409, "报表参考日期与原发表日期不同，请核对原记录。")
        if result.get("trendDate") is not None:
            date.fromisoformat(result["trendDate"])
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        raise HTTPException(409, "无法核实作品、日期或阅读人数，未入账。") from None
    return {key: result.get(key) for key in (
        "workId", "source", "timezone", "ref_date", "total_read_uv", "begin_timestamp", "end_timestamp",
        "pages", "trendDate", "lastDayCovered", "reportingComplete",
    )}


def preferences(db, account):
    configured = policy(db, account)
    mode = configured.get("feedbackMode")
    if mode and mode not in ("主动读取", "事件接收与主动对账"):
        raise HTTPException(409, f"当前账号包选择了{mode}，请在反馈设置核对主动读取权限。")
    text = configured.get("reconcile", "")
    limit = re.search(r"(?:每天|每日|单日)\s*(?:最多|限|核对|读取|查询|对账|上限)?\s*([0-9]{1,6}|一)\s*次", text)
    interval = re.search(r"(?:间隔|每)\s*([0-9]{1,5})\s*(分钟|小时)", text)
    return dict(version=configured.get("version"), mode=mode, reconcile=text,
                limit=int(limit[1].replace("一", "1")) if limit else None,
                seconds=int(interval[1]) * (60 if interval[2] == "分钟" else 3600) if interval else 0)


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS wechat_uv_request(
        id TEXT PRIMARY KEY, account TEXT NOT NULL, generation INTEGER NOT NULL, publication TEXT NOT NULL,
        days INTEGER NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL, requested TEXT NOT NULL,
        state TEXT NOT NULL, finished TEXT, error TEXT, observation TEXT, digest TEXT)""")
    db.execute("""CREATE INDEX IF NOT EXISTS wechat_uv_scope
        ON wechat_uv_request(account,generation,publication,requested)""")
    db.execute("""CREATE TABLE IF NOT EXISTS wechat_uv_evidence(
        request TEXT PRIMARY KEY REFERENCES wechat_uv_request(id), policy TEXT NOT NULL,
        receipt TEXT NOT NULL, metadata TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS wechat_uv_observation(
        id TEXT PRIMARY KEY REFERENCES wechat_uv_request(id), series TEXT NOT NULL,
        revision INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(series,revision))""")


def interrupted(directory, account):
    path = directory.root / ("wechat-statistics-" + account + ".lock")
    if not path.exists():
        return True
    lock = FileLock(path)
    if not lock.acquire(blocking=False):
        return False
    lock.close()
    return True


def history(directory, account, generation, pid, request_id=None, *, owns_lock=False):
    with readonly(directory.root / "accounts.sqlite3") as db:
        if not has_table(db, "wechat_uv_request"):
            return []
        with_evidence = has_table(db, "wechat_uv_evidence")
        query = """SELECT r.id requestId,r.start,r.end,r.days,r.requested requestedAt,r.finished observedAt,
                   r.state,r.error,r.observation observationId,r.digest responseDigest,o.revision,o.body
                   FROM wechat_uv_request r LEFT JOIN wechat_uv_observation o ON r.observation=o.id
                   WHERE r.account=? AND r.generation=? AND r.publication=?"""
        if with_evidence:
            query = query.replace("o.revision,o.body", "o.revision,o.body,e.metadata,e.policy,e.receipt").replace(
                "WHERE r.account", "LEFT JOIN wechat_uv_evidence e ON e.request=r.id WHERE r.account")
        args = [account, generation, pid]
        if request_id:
            query += " AND r.id=?"
            args.append(request_id)
        rows = [dict(r) for r in db.execute(query+" ORDER BY r.rowid DESC LIMIT 100", args)]
    for row in rows:
        body = row.pop("body")
        row["reading"] = json.loads(body) if body else None
        if with_evidence:
            extra = row.pop("metadata")
            row["policyVersion"] = json.loads(row.pop("policy") or "{}").get("version")
            if row["reading"] and extra:
                row["reading"].update(json.loads(extra))
                if checksum(row["reading"]) != row["responseDigest"]:
                    raise HTTPException(409, "本地报表摘要不一致，请核对原请求。")
        if row["state"] == "running" and (owns_lock or interrupted(directory, account)):

            row.update(state="unknown", error="原查询中断或未确认，未自动再次访问平台。")
    return rows


def collect(directory, account, generation, pub, days, request_id, verify, read, *, refresh=False):
    pid = pub["publicationId"]
    lock = FileLock(directory.root / ("wechat-statistics-" + account + ".lock"))
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "本号已有查询进行中，请稍后查看本地结果。")
    try:
        with running_writer(directory.root):
            context, fingerprint = verify()
            prior = history(directory, account, generation, pid, request_id, owns_lock=True)
            if prior:
                if prior[0]["days"] != days:
                    raise HTTPException(409, "原请求已绑定其他查询范围")
                return prior[0]
            start, end = dates(days)
            reused = None
            with directory.db() as db:
                db.execute("BEGIN IMMEDIATE")
                tables(db)
                settings = preferences(db, account)
                if db.execute("SELECT 1 FROM wechat_uv_request WHERE id=?", (request_id,)).fetchone():
                    raise HTTPException(409, "请求编号已有其他归属")
                db.execute("UPDATE wechat_uv_request SET state='unknown',error='原查询中断，未自动重发。' "
                           "WHERE account=? AND state='running'", (account,))
                last = db.execute(
                    "SELECT * FROM wechat_uv_request WHERE account=? AND generation=? AND publication=? "
                    "AND start=? AND end=? AND state!='reused' ORDER BY rowid DESC LIMIT 1",
                    (account, generation, pid, start, end),
                ).fetchone()
                clock = datetime.now(timezone.utc)
                prior_evidence = last and db.execute("SELECT * FROM wechat_uv_evidence WHERE request=?", (last["id"],)).fetchone()
                if (not refresh and prior_evidence and json.loads(prior_evidence["policy"]) == settings
                        and last["state"] == "observed"
                        and clock - datetime.fromisoformat(last["finished"]) < timedelta(seconds=REUSE_SECONDS)):
                    reused = last
                    db.execute("INSERT INTO wechat_uv_request VALUES(?,?,?,?,?,?,?,?,'reused',?,NULL,?,?)",
                               (request_id, account, generation, pid, days, start, end, now(),
                                last["finished"], last["observation"], last["digest"]))
                else:
                    attempts = db.execute("SELECT count(*) FROM wechat_uv_request WHERE account=? AND end=? AND state!='reused'",
                                          (account, end)).fetchone()[0]
                    if settings["limit"] is not None and attempts >= settings["limit"]:
                        raise HTTPException(429, "已达账号包约定的本号每日查询次数，请次日再查。")
                    previous = db.execute("SELECT requested FROM wechat_uv_request WHERE account=? AND state!='reused' "
                                          "ORDER BY rowid DESC LIMIT 1", (account,)).fetchone()
                    if previous and clock-datetime.fromisoformat(previous[0]) < timedelta(seconds=settings["seconds"]):
                        raise HTTPException(429, "尚未到账号包约定的下一次读取时间。")
                    db.execute("INSERT INTO wechat_uv_request VALUES(?,?,?,?,?,?,?,?,'running',NULL,NULL,NULL,NULL)",
                               (request_id, account, generation, pid, days, start, end, now()))
                db.execute("INSERT INTO wechat_uv_evidence VALUES(?,?,?,?)",
                           (request_id, json.dumps(settings, sort_keys=True), pub["readbackSha256"],
                            prior_evidence["metadata"] if reused else None))
            if reused:
                return history(directory, account, generation, pid, request_id)[0]
            try:
                sample = validate(read(context, fingerprint, start, end), pub, start, end)
                if verify() != (context, fingerprint):
                    raise HTTPException(409, "查询期间授权已变更，未入账。")
                with directory.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    current = directory._row(db, account)
                    if preferences(db, account) != settings:
                        raise HTTPException(409, "查询期间账号包已变更，未入账。")
                    if (directory._resolve(current, generation, "collect") != context
                            or directory._resolve(current, generation, "browser_draft_read") != context):
                        raise HTTPException(409, "授权已变更，未入账。")
                    series = checksum([account, generation, pid, "total_read_uv", start, end,
                                       sample["begin_timestamp"], sample["end_timestamp"]])
                    old = db.execute("SELECT * FROM wechat_uv_observation WHERE series=? ORDER BY revision DESC LIMIT 1",
                                     (series,)).fetchone()
                    if old and json.loads(old["body"])["total_read_uv"] == sample["total_read_uv"]:
                        oid = old["id"]
                    else:
                        oid = request_id
                        db.execute("INSERT INTO wechat_uv_observation VALUES(?,?,?,?)",
                                   (oid, series, old["revision"]+1 if old else 1, json.dumps(sample)))
                    metadata = {k: sample[k] for k in ("pages", "trendDate")}
                    db.execute("UPDATE wechat_uv_evidence SET metadata=? WHERE request=?",
                               (json.dumps(metadata), request_id))
                    db.execute("UPDATE wechat_uv_request SET state='observed',finished=?,observation=?,digest=? WHERE id=?",
                               (now(), oid, checksum(sample), request_id))
            except (HTTPException, OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
                message = error.detail if isinstance(error, HTTPException) else ERRORS["runner"]
                with directory.db() as db:
                    db.execute("UPDATE wechat_uv_request SET state='failed',finished=?,error=? WHERE id=?",
                               (now(), message, request_id))
            return history(directory, account, generation, pid, request_id)[0]
    finally:
        lock.close()
