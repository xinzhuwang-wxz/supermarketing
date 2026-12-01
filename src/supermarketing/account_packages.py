"""Versioned operating-account packages and explicit multi-account edit plans."""

from contextlib import contextmanager
from hashlib import sha256
import json
from uuid import uuid4

from fastapi import HTTPException

FIELDS = {
    "audience": "受众",
    "rules": "图文规则",
    "examples": "正例",
    "counterexamples": "反例",
    "skills": "技能",
    "preferences": "偏好",
    "delivery": "交付政策",
    "limit": "交付上限",
    "measurement": "度量窗口",
}
EMPTY = {field: "" for field in FIELDS}
EDITOR = "本机运营"


class AccountPackages:
    def __init__(self, directory):
        self.directory = directory

    @contextmanager
    def db(self):
        with self.directory.db() as db:
            db.executescript(
                """
            CREATE TABLE IF NOT EXISTS package_head(account TEXT PRIMARY KEY REFERENCES account(id), revision INTEGER NOT NULL, active INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS package_version(account TEXT NOT NULL REFERENCES account(id), version INTEGER NOT NULL, parent INTEGER NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(account,version));
            CREATE TABLE IF NOT EXISTS package_style_reference(
                account TEXT NOT NULL, version INTEGER NOT NULL, step TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(account,version,step),
                FOREIGN KEY(account,version) REFERENCES package_version(account,version));
            CREATE TABLE IF NOT EXISTS package_fact(id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES account(id), text TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS package_fact_grant(fact TEXT NOT NULL REFERENCES package_fact(id), account TEXT NOT NULL REFERENCES account(id), PRIMARY KEY(fact,account));
            CREATE TABLE IF NOT EXISTS package_batch(id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES account(id), field TEXT NOT NULL, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS package_batch_item(batch TEXT NOT NULL REFERENCES package_batch(id), account TEXT NOT NULL REFERENCES account(id), revision INTEGER NOT NULL, parent INTEGER NOT NULL, initial_revision INTEGER NOT NULL, initial_parent INTEGER NOT NULL, state TEXT NOT NULL, version INTEGER, PRIMARY KEY(batch,account));
            CREATE TABLE IF NOT EXISTS package_release(id TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES account(id), body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS package_release_account ON package_release(account);
            CREATE TABLE IF NOT EXISTS package_command(id TEXT PRIMARY KEY, owner TEXT NOT NULL, digest TEXT NOT NULL, result TEXT NOT NULL);
            """
            )
            db.execute("BEGIN IMMEDIATE")
            yield db

    def head(self, db, account):
        self.directory._row(db, account)
        db.execute("INSERT OR IGNORE INTO package_head VALUES(?,0,0)", (account,))
        db.execute(
            "INSERT OR IGNORE INTO package_version VALUES(?,0,0,?,?)",
            (account, EDITOR, json.dumps(EMPTY)),
        )
        return db.execute(
            "SELECT * FROM package_head WHERE account=?", (account,)
        ).fetchone()

    @staticmethod
    def style_references(db, account, version):
        return [json.loads(row[0]) for row in db.execute(
            "SELECT body FROM package_style_reference WHERE account=? AND version=? ORDER BY step",
            (account, version),
        )]

    @staticmethod
    def version(db, account, number):
        row = db.execute(
            "SELECT * FROM package_version WHERE account=? AND version=?",
            (account, number),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "此账号包版本不存在")
        return {
            "version": row["version"],
            "parent": row["parent"],
            "author": row["author"],
            "fields": {**EMPTY, **json.loads(row["body"])},
            "styleReferences": AccountPackages.style_references(db, account, number),
        }

    def inspect(self, account):
        with self.db() as db:
            head = self.head(db, account)
            versions = [
                self.version(db, account, r[0])
                for r in db.execute(
                    "SELECT version FROM package_version WHERE account=? ORDER BY version DESC",
                    (account,),
                )
            ]
            facts = [
                dict(r)
                for r in db.execute(
                    "SELECT f.id,f.owner,f.text FROM package_fact f JOIN package_fact_grant g ON f.id=g.fact WHERE g.account=? ORDER BY f.rowid",
                    (account,),
                )
            ]
            return {
                "accountId": account,
                "revision": head["revision"],
                "active": head["active"],
                "versions": versions,
                "facts": facts,
            }

    def pin(self, account, version=None):
        """Read the effective package or a previously pinned version for this account."""
        with self.db() as db:
            head = self.head(db, account)
            return self.version(
                db, account, head["active"] if version is None else version
            )

    def append(self, db, account, parent, fields, references=None):
        previous = self.version(db, account, parent)
        if references is None:
            references = previous["styleReferences"]
        number = db.execute(
            "SELECT max(version)+1 FROM package_version WHERE account=?", (account,)
        ).fetchone()[0]
        db.execute(
            "INSERT INTO package_version VALUES(?,?,?,?,?)",
            (account, number, parent, EDITOR, json.dumps(fields, ensure_ascii=False)),
        )
        db.executemany(
            "INSERT INTO package_style_reference VALUES(?,?,?,?)",
            ((account, number, ref["step"], json.dumps(ref)) for ref in references),
        )
        db.execute(
            "UPDATE package_head SET revision=revision+1 WHERE account=?", (account,)
        )
        return number

    def overview_batch(self, db, account, batch):
        plan = db.execute(
            "SELECT * FROM package_batch WHERE id=? AND owner=?", (batch, account)
        ).fetchone()
        if not plan:
            raise HTTPException(404, "此账号没有该批量任务")
        items = [
            dict(r)
            for r in db.execute(
                "SELECT account,revision,parent,initial_revision,initial_parent,state,version FROM package_batch_item WHERE batch=? ORDER BY rowid",
                (batch,),
            )
        ]
        return {
            "batch": batch,
            "field": plan["field"],
            "value": plan["value"],
            "items": items,
        }

    def frozen_batches(self, account):
        with self.db() as db:
            return [
                self.overview_batch(db, account, row[0])
                for row in db.execute(
                    "SELECT id FROM package_batch WHERE owner=? ORDER BY rowid DESC",
                    (account,),
                )
            ]

    def write(self, account, key, payload):
        action = payload["action"]
        digest = sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        with self.db() as db:
            previous = db.execute(
                "SELECT * FROM package_command WHERE id=?", (key,)
            ).fetchone()
            if previous:
                if previous["owner"] != account or previous["digest"] != digest:
                    raise HTTPException(409, "命令标识已用于其他内容")
                return json.loads(previous["result"])
            head = self.head(db, account)
            result = {}
            if action in {"candidate", "activate"}:
                if payload["revision"] != head["revision"]:
                    base = self.version(db, account, payload["parent"])["fields"]
                    latest = db.execute(
                        "SELECT body FROM package_version WHERE account=? ORDER BY version DESC LIMIT 1",
                        (account,),
                    ).fetchone()
                    fields = {**EMPTY, **json.loads(latest["body"])}
                    changed = [FIELDS[k] for k in FIELDS if base[k] != fields[k]]
                    raise HTTPException(
                        409,
                        f"版本冲突：目录修订 {payload['revision']} → {head['revision']}，生效版 v{head['active']}；差异字段："
                        + ("、".join(changed) or "生效指针或前版"),
                    )
                if action == "candidate":
                    fields = payload["fields"]
                    if set(fields) != set(FIELDS):
                        raise HTTPException(422, "账号包字段不完整")
                    references = payload.get("styleReferences")
                    if references:
                        raise HTTPException(422, "媒体样本扩展未包含在核心预览中")
                    result["version"] = self.append(db, account, payload["parent"], fields, references)
                else:
                    releases = [
                        json.loads(row[0])
                        for row in db.execute(
                            "SELECT body FROM package_release WHERE account=? ORDER BY rowid DESC",
                            (account,),
                        )
                    ]
                    if any(entry["state"] in {"active", "paused"}
                           or entry["candidateVersion"] == payload["version"] for entry in releases):
                        raise HTTPException(409, "限域试用版本须通过试用决定变更指针")
                    self.version(db, account, payload["version"])
                    db.execute(
                        "UPDATE package_head SET active=?,revision=revision+1 WHERE account=?",
                        (payload["version"], account),
                    )
                    result["active"] = payload["version"]
            elif action == "share":
                text = payload["value"].strip()
                if not text:
                    raise HTTPException(422, "共享事实不能为空")
                fid = str(uuid4())
                db.execute(
                    "INSERT INTO package_fact VALUES(?,?,?)", (fid, account, text)
                )
                for target in dict.fromkeys([account, *payload["targets"]]):
                    self.directory._row(db, target)
                    db.execute(
                        "INSERT INTO package_fact_grant VALUES(?,?)", (fid, target)
                    )
                result["factId"] = fid
            elif action == "freeze":
                if len(set(payload["targets"])) < 2 or payload["field"] not in FIELDS:
                    raise HTTPException(422, "请选至少两个不同目标账号及有效字段")
                batch = str(uuid4())
                db.execute(
                    "INSERT INTO package_batch VALUES(?,?,?,?)",
                    (batch, account, payload["field"], payload["value"]),
                )
                for target in dict.fromkeys(payload["targets"]):
                    target_head = self.head(db, target)
                    marks = (target_head["revision"], target_head["active"])
                    db.execute(
                        "INSERT INTO package_batch_item VALUES(?,?,?,?,?,?,'pending',NULL)",
                        (batch, target, *marks, *marks),
                    )
                result = self.overview_batch(db, account, batch)
            elif action in {"apply", "rebase"}:
                batch = payload["batch"]
                plan = self.overview_batch(db, account, batch)
                if action == "rebase":
                    target = payload["target"]
                    conflict = next(
                        (
                            i
                            for i in plan["items"]
                            if i["account"] == target and i["state"] == "conflict"
                        ),
                        None,
                    )
                    if not conflict:
                        raise HTTPException(409, "目标账号没有待处理冲突")
                    current = self.head(db, target)
                    db.execute(
                        "UPDATE package_batch_item SET revision=?,parent=?,state='pending' WHERE batch=? AND account=?",
                        (current["revision"], current["active"], batch, target),
                    )
                else:
                    for item in plan["items"]:
                        if item["state"] != "pending":
                            continue
                        target = item["account"]
                        target_head = self.head(db, target)
                        if target_head["revision"] != item["revision"]:
                            db.execute(
                                "UPDATE package_batch_item SET state='conflict' WHERE batch=? AND account=?",
                                (batch, target),
                            )
                            continue
                        fields = self.version(db, target, item["parent"])[
                            "fields"
                        ]
                        fields[plan["field"]] = plan["value"]
                        number = self.append(db, target, item["parent"], fields)
                        db.execute(
                            "UPDATE package_batch_item SET state='saved',version=? WHERE batch=? AND account=?",
                            (number, batch, target),
                        )
                result = self.overview_batch(db, account, batch)
            db.execute(
                "INSERT INTO package_command VALUES(?,?,?,?)",
                (key, account, digest, json.dumps(result)),
            )
            return result
