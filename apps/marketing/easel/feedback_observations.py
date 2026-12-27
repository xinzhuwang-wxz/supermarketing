"""Immutable publication snapshots and account-scoped, reproducible feedback reports."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, model_validator

from .manual_deliveries import Deliveries, encoded
from .dispatch_authority import has_table, readonly
from .marketing_signals import signal_database, stored_signal_revision
from .operating_accounts_api import selected_account
from .recovery_fence import running_writer

WORK_COUNTS = {
    "plays": ("播放量", "次"),
    "work_likes": ("点赞量", "次"),
    "saves": ("收藏量", "次"),
    "cost_fen": ("实际成本", "分"),
    "revenue_fen": ("实际收入", "分"),
}
PAIR = {"plays": "work_likes", "work_likes": "plays", "cost_fen": "revenue_fen", "revenue_fen": "cost_fen"}


METRICS = {
    **{
        key: dict(name=name, unit=unit, denominator="观察窗内的具名作品", aggregation="sum", version=1)
        for key, (name, unit) in WORK_COUNTS.items()
    },
    "valid_questions": {
        "name": "有效问题数",
        "unit": "条",
        "denominator": "观察窗内的具名作品",
        "aggregation": "sum",
        "version": 1,
    },
    "impressions": {
        "name": "曝光量",
        "unit": "次",
        "denominator": "观察窗内的具名作品",
        "aggregation": "sum",
        "version": 1,
    },
    "views": {
        "name": "阅读量",
        "unit": "次",
        "denominator": "观察窗内的具名作品",
        "aggregation": "sum",
        "version": 1,
    },
    "engagement_rate": {
        "name": "互动率",
        "unit": "%",
        "denominator": "曝光次数",
        "aggregation": "pooled_percent",
        "version": 1,
    },
    "followers": {
        "name": "账号粉丝数",
        "unit": "人",
        "denominator": "具名账号",
        "aggregation": "sum",
        "version": 1,
    },
}
Source = Literal["manual", "import", "simulation"]


def utc(value):
    return value.astimezone(timezone.utc).isoformat()


def now():
    return datetime.now(timezone.utc).isoformat()


def checksum(value):
    return sha256(encoded(value).encode()).hexdigest()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    source: Source
    evidence: str = Field(min_length=1, max_length=2000)


class Publication(Input):
    deliveryId: UUID
    snapshotKey: str = Field(min_length=1, max_length=180)
    observedAt: AwareDatetime
    sameAsDelivered: bool
    actualTitle: str = Field(default="", max_length=300)
    actualText: str = Field(default="", max_length=100000)

    @model_validator(mode="after")
    def concrete(self):
        if self.sameAsDelivered and (self.actualTitle or self.actualText):
            raise ValueError("采用原交付和提供实际改稿不能同时选择")
        if not self.sameAsDelivered and (not self.actualTitle or not self.actualText):
            raise ValueError("实际改稿需要提供观察到的标题和正文")
        return self


class OperationPublication(BaseModel):
    bindingGeneration: StrictInt | None = Field(default=None, ge=0)
    accountId: UUID
    operationId: str = Field(pattern=r"^[0-9a-f]{32}$")


class PublicationTime(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    bindingGeneration: StrictInt = Field(ge=0)
    publicationId: UUID
    publishedAt: AwareDatetime
    evidence: str = Field(min_length=1, max_length=2000)
    baseRevision: StrictInt = Field(ge=0)


class Observation(Input):
    missingReason: str = Field(default="", max_length=1000, exclude_if=lambda value: not value)
    eventId: str = Field(min_length=1, max_length=180)
    revision: int = Field(ge=1, le=1000000, strict=True)
    supersedes: str = Field(default="", max_length=180)
    reason: str = Field(default="", max_length=2000)
    scope: Literal["work", "account", "unmapped"]
    publicationId: UUID | None = None
    externalRef: str = Field(default="", max_length=1000)
    metric: Literal[
        "valid_questions", "views", "impressions", "engagement_rate", "followers",
        "plays", "work_likes", "saves", "cost_fen", "revenue_fen",
    ]
    windowStart: AwareDatetime
    windowEnd: AwareDatetime
    observedAt: AwareDatetime
    sourceReceivedAt: AwareDatetime | None = None
    value: int | None = Field(ge=0, le=10**15, strict=True)
    denominatorValue: int | None = Field(default=None, ge=0, le=10**15, strict=True)

    @model_validator(mode="after")
    def consistent(self):
        if self.windowEnd <= self.windowStart:
            raise ValueError("观察窗结束须晚于开始")
        if self.revision > 1 and (not self.supersedes or not self.reason):
            raise ValueError("更正需要原事件与原因")
        if self.revision == 1 and self.supersedes:
            raise ValueError("首版没有被替换事件")
        if (self.scope == "work") != bool(self.publicationId):
            raise ValueError("作品指标须选已映射的实际快照；账号或未映射项不选作品")
        if self.scope == "unmapped" and not self.externalRef:
            raise ValueError("请保留待映射的外部标识或来源说明")
        if self.scope == "account" and self.externalRef:
            raise ValueError("账号汇总不能带作品引用")
        if self.metric in WORK_COUNTS:
            if self.scope == "account":
                raise ValueError("请按作品登记播放、互动或收支")
            if self.value is None and not self.missingReason:
                raise ValueError("缺数时请写明缺失原因")
            if self.observedAt < self.windowEnd:
                raise ValueError("请在窗口结束后登记完整观察")
        if self.metric == "followers" and self.scope == "work":
            raise ValueError("粉丝数是账号级指标")
        if self.metric != "engagement_rate" and self.denominatorValue is not None:
            raise ValueError("此计数指标无需曝光分母")
        if self.sourceReceivedAt and self.sourceReceivedAt < self.observedAt:
            raise ValueError("来源接收时间不能早于观察时间")
        return self


class ImportBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accountId: UUID
    observations: list[Observation] = Field(min_length=1, max_length=500)


class Question(Input):
    publicationId: UUID
    questionKey: str = Field(min_length=1, max_length=180)
    text: str = Field(min_length=1, max_length=2000)
    observedAt: AwareDatetime


class ZhihuQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    readId: UUID
    publicationId: UUID
    commentId: StrictInt | str
    text: str = Field(min_length=1, max_length=2000)


def zhihu_comment_id(value):
    if type(value) not in (str, int):
        return None
    value = str(value)
    return value if re.fullmatch(r"[0-9]{1,30}", value) else None


def zhihu_text_digest(text):
    return sha256(text.encode()).hexdigest()


def matches_zhihu_article(publication, generation, article_id):
    return (publication.get("source") != "simulation" and publication["platform"] == "zhihu"
            and publication["bindingGeneration"] == generation and zhihu_article(publication["workLink"], article_id))


def zhihu_article(value, article_id):
    try:
        link = urlsplit(value)
    except ValueError:
        return False
    return (
        link.scheme == "https"
        and link.netloc == "zhuanlan.zhihu.com"
        and link.path in (f"/p/{article_id}", f"/p/{article_id}/")
    )


class Disposition(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    action: Literal["continue", "opportunity"]
    actor: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=1000)


def rehearsal_deliveries(db, account):
    if not has_table(db, "manual_delivery_simulation"):
        return set()
    return {row[0] for row in db.execute(
        "SELECT s.delivery FROM manual_delivery_simulation s JOIN manual_delivery d ON s.delivery=d.id WHERE d.account=?",
        (account,),
    )}


def observation_basis(source, publication_source):
    # A manually entered number on a rehearsal snapshot is still a rehearsal.
    return "simulation" if "simulation" in (source, publication_source) else "observed"


def observation_position(item, publication_source):
    basis = observation_basis(item["source"], publication_source)
    subject = item.get("deliveryId") or item.get("publicationId") or item.get("externalRef") or item["accountId"]
    return basis, item["scope"], item["metric"], item["windowStart"], item["windowEnd"], subject


def latest_observations(db, account, window_keys=None):
    """Project legacy and current revisions together without rewriting frozen observations."""
    query = """SELECT o.*, coalesce(json_extract(p.body, '$.source'),
               json_extract(o.body,'$.observationBasis')) AS publication_source
               FROM feedback_observation o LEFT JOIN feedback_publication p
                 ON p.id=json_extract(o.body,'$.publicationId') AND p.account=o.account
               WHERE o.account=?"""
    params = [account]
    if window_keys:
        query += " AND o.report_key IN (?,?)"
        params.extend(window_keys)
    else:
        query += " AND json_extract(o.body,'$.scope')='work'"
    latest = {}
    for row in db.execute(query + " ORDER BY o.revision DESC", params):
        item = json.loads(row["body"])
        if all(field in item for field in ("metric", "windowStart", "windowEnd")):
            key = observation_position(item, row["publication_source"])
        else:
            # Older work projections may carry only a series ID and the observed value.
            key = (observation_basis(item["source"], row["publication_source"]), row["series"])
        latest.setdefault(key, (row["digest"], item))
    return latest


def report_basis(manifest, publication_sources):
    if "observationBasis" in manifest:
        return manifest["observationBasis"]
    bases = {
        observation_basis(ref["source"], publication_sources.get(ref["publicationId"]))
        for ref in manifest["inputs"]
    }
    return bases.pop() if len(bases) == 1 else "mixed"


class Feedback:
    def __init__(self, directory, normalize_work_link=None):
        self.directory = directory
        self.deliveries = Deliveries(directory)
        self.normalize_work_link = normalize_work_link or (lambda _platform, link: link)

    @contextmanager
    def db(self):
        if not (self.directory.root / "signals.sqlite3").is_file():
            with signal_database(self.directory.root):
                pass
        with self.deliveries.creatives.db() as db:
            self.deliveries.tables(db)
            for ddl in (
                """CREATE TABLE IF NOT EXISTS feedback_publication(id TEXT PRIMARY KEY,account TEXT NOT NULL,
                   key TEXT NOT NULL,delivery TEXT NOT NULL REFERENCES manual_delivery,link TEXT NOT NULL,
                   signature TEXT NOT NULL,body TEXT NOT NULL,UNIQUE(account,key))""",
                """CREATE TABLE IF NOT EXISTS feedback_operation_publication(id TEXT PRIMARY KEY,account TEXT NOT NULL,
                   operation TEXT NOT NULL UNIQUE,link TEXT NOT NULL UNIQUE,signature TEXT NOT NULL,body TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS feedback_manuscript_publication(
                   id TEXT PRIMARY KEY,account TEXT NOT NULL,variant TEXT NOT NULL,revision INTEGER NOT NULL,
                   namespace TEXT NOT NULL,platform TEXT NOT NULL,work_key TEXT NOT NULL,body TEXT NOT NULL,
                   UNIQUE(account,variant,revision),UNIQUE(namespace,platform,work_key))""",
                """CREATE TABLE IF NOT EXISTS feedback_publication_time(
                   account TEXT NOT NULL,subject TEXT NOT NULL,revision INTEGER NOT NULL,
                   body TEXT NOT NULL,PRIMARY KEY(account,subject,revision))""",
                """CREATE TABLE IF NOT EXISTS feedback_observation(id TEXT PRIMARY KEY,account TEXT NOT NULL,event TEXT NOT NULL,
                   series TEXT NOT NULL,revision INTEGER NOT NULL,report_key TEXT NOT NULL,body TEXT NOT NULL,digest TEXT NOT NULL,
                   UNIQUE(account,event),UNIQUE(account,series,revision))""",
                "CREATE INDEX IF NOT EXISTS feedback_by_report ON feedback_observation(report_key,series,revision)",
                """CREATE TABLE IF NOT EXISTS feedback_report(id TEXT PRIMARY KEY,account TEXT NOT NULL,key TEXT NOT NULL,
                   version INTEGER NOT NULL,body TEXT NOT NULL,UNIQUE(key,version))""",
                """CREATE TABLE IF NOT EXISTS feedback_question(id TEXT PRIMARY KEY,account TEXT NOT NULL,key TEXT NOT NULL,
                   publication TEXT NOT NULL REFERENCES feedback_publication,signature TEXT NOT NULL,body TEXT NOT NULL,
                   disposition TEXT,UNIQUE(account,key))""",
                """CREATE TABLE IF NOT EXISTS feedback_zhihu_read(
                   id TEXT PRIMARY KEY,account TEXT NOT NULL,generation INTEGER NOT NULL,
                   article TEXT NOT NULL,source_url TEXT NOT NULL,observed TEXT NOT NULL,
                   publications TEXT NOT NULL,comments TEXT NOT NULL)""",
            ):
                db.execute(ddl)
            yield db

    @staticmethod
    def publication(db, account, pid):
        row = db.execute(
            """SELECT body FROM feedback_publication WHERE account=? AND id=?
               UNION ALL SELECT body FROM feedback_operation_publication WHERE account=? AND id=?
               UNION ALL SELECT body FROM feedback_manuscript_publication WHERE account=? AND id=?""",
            (account, str(pid)) * 3,
        ).fetchone()
        if not row:
            raise HTTPException(404, "当前账号没有此实际作品快照")
        pub = json.loads(row[0])
        if pub.get("deliveryId") in rehearsal_deliveries(db, account) and pub.get("source") != "simulation":
            raise HTTPException(409, "演练交付与快照来源不一致，请核查原登记")
        return pub

    @staticmethod
    def time_key(publication):
        if publication.get("source") == "simulation":
            return "simulation:" + publication["publicationId"]
        delivery = publication.get("deliveryId")
        return "delivery:" + delivery if delivery else "publication:" + publication["publicationId"]

    def record_time(self, account, req, *, simulation=False):
        """Keep time evidence separate. Frozen reports hash the original publication JSON."""
        if str(req.accountId) != account or self.directory.get(account)["bindingGeneration"] != req.bindingGeneration:
            raise HTTPException(409, "账号绑定已变更，请切回原账号核对")
        with self.db() as db:
            pub = self.publication(db, account, req.publicationId)
            if pub.get("platform") == "wechat-oa" and pub.get("operationId"):
                raise HTTPException(409, "公众号发表时间取自后台历史记录，请核对原操作")
            if pub.get("bindingGeneration") != req.bindingGeneration:
                raise HTTPException(409, "请核对原发表记录的绑定代次")
            if pub.get("source") not in (("simulation",) if simulation else ("manual", "import")):
                raise HTTPException(409, "演练时间和实际发表时间必须从对应快照分开登记")
            label = "演练" if simulation else "实发"
            try:
                seen = datetime.fromisoformat(pub["observedAt"])
                if seen.tzinfo is None or req.publishedAt > min(seen, datetime.now(timezone.utc)):
                    raise ValueError
            except (TypeError, ValueError, KeyError):
                raise HTTPException(409, f"{label}时间须有原快照依据，且不晚于观察时间或当前时间") from None
            if pub.get("manuscriptId") and pub["manualPublishedOn"] != req.publishedAt.date().isoformat():
                raise HTTPException(409, "请按日历原登记日期填写时间，并核对时区")
            if pub.get("deliveryId"):
                delivery = self.deliveries.view(db, self.deliveries.row(db, pub["deliveryId"], account))
                day = delivery.get("manualPublishedOn")
                if not day or delivery["versionId"] != pub["versionId"] or delivery["workLink"] != pub["workLink"]:
                    raise HTTPException(409, f"{label}日期、版本或链接与原人工登记不一致，请核对原交付")
                if day != req.publishedAt.date().isoformat():
                    raise HTTPException(409, f"{label}时间的日期须与首次登记的 {day} 一致，请核对日期和时区")
            key = self.time_key(pub)
            current = db.execute("SELECT revision,body FROM feedback_publication_time WHERE account=? AND subject=? "
                                 "ORDER BY revision DESC LIMIT 1", (account, key)).fetchone()
            previous = current["revision"] if current else 0
            record = {**req.model_dump(mode="json"), "publishedAt": utc(req.publishedAt),
                      "reportedAt": req.publishedAt.isoformat(), "revision": req.baseRevision + 1}
            if simulation:
                record["basis"] = "simulation"
            prior = json.loads(current["body"]) if current else {}
            if prior and all(prior.get(key) == value for key, value in record.items()):
                return {**prior, "duplicate": True}
            if previous != req.baseRevision:
                raise HTTPException(409, f"{label}时间已有新登记，请刷新反馈后核对")
            if self.directory.get(account)["bindingGeneration"] != req.bindingGeneration:
                raise HTTPException(409, "保存期间账号绑定已变化")
            from .feedback_reconciliation import freeze_plan, historical_plan
            if prior or pub.get("publishedAt"):
                record["windowPlan"] = historical_plan((prior or pub).get("windowPlan"))
            else:
                record["windowPlan"] = freeze_plan(self.directory, account)
            record["recordedAt"] = now()
            db.execute("INSERT INTO feedback_publication_time VALUES (?,?,?,?)",
                       (account, key, record["revision"], encoded(record)))
            return record

    def require_zhihu_read_target(self, account, generation, article_id):
        """Explicitly authorized independent reads remain possible. Rehearsals cannot supply a live target."""
        with readonly(self.directory.root / "signals.sqlite3") as db:
            if not has_table(db, "manual_delivery"):
                return
            db.execute("BEGIN")
            simulated = rehearsal_deliveries(db, account)
            practice = False
            snapshotted = set()
            if has_table(db, "feedback_publication"):
                for row in db.execute("""
                    SELECT p.delivery,p.link,json_extract(p.body,'$.source') source FROM feedback_publication p
                    JOIN manual_delivery d ON d.id=p.delivery AND d.account=p.account
                    WHERE d.account=? AND d.generation=? AND d.platform='zhihu'""", (account, generation)):
                    if zhihu_article(row["link"], article_id):
                        if row["delivery"] not in simulated and row["source"] != "simulation":
                            return
                        snapshotted.add(row["delivery"])
                        practice = True
            if has_table(db, "manual_delivery_event"):
                for row in db.execute("""
                    SELECT d.id,e.link FROM manual_delivery_event e JOIN manual_delivery d ON d.id=e.delivery
                    WHERE d.account=? AND d.generation=? AND d.platform='zhihu' AND e.action='confirm'""",
                                      (account, generation)):
                    if row["id"] not in snapshotted and zhihu_article(row["link"], article_id):
                        if row["id"] not in simulated:
                            return
                        practice = True
            if practice:
                raise HTTPException(409, "该链接仅有演练记录，不能用于平台评论读取")

    def work_key(self, platform, link):
        # Use exactly the article identity accepted by the scoped comment reader.
        if platform == "wechat-oa":
            from .feedback_wechat import canonical_link
            return canonical_link(link)
        if platform == "xiaohongshu":
            url = urlsplit(link)
            match = re.fullmatch(r"/(?:explore|discovery/item)/([A-Fa-f0-9]{24})/?", url.path)
            if match and url.hostname in {"www.xiaohongshu.com", "xiaohongshu.com"}:
                return "https://www.xiaohongshu.com/explore/" + match[1].lower()
        if platform == "zhihu":
            try:
                article = re.fullmatch(r"/p/([0-9]+)/?", urlsplit(link).path)
                if article and zhihu_article(link, article[1]):
                    return "https://zhuanlan.zhihu.com/p/" + article[1]
            except ValueError:
                pass
        return self.normalize_work_link(platform, link)

    def _claimed_by_delivery(self, db, platform, work_key, except_delivery=None, *, rehearsal_account=None):
        if db.execute("SELECT 1 FROM feedback_manuscript_publication WHERE namespace=? AND platform=? AND work_key=?",
                      (rehearsal_account or "", platform, work_key)).fetchone():
            raise HTTPException(409, "此作品已关联日历稿件，请在作品复盘中打开原快照")
        # An old simulation observation on an actual handoff does not release the actual work URL.
        # Only the explicit delivery-wide marker creates a separate rehearsal namespace.
        marked = ("EXISTS(SELECT 1 FROM manual_delivery_simulation s WHERE s.delivery=p.delivery)"
                  if has_table(db, "manual_delivery_simulation") else "0")
        links = db.execute(
            f"""SELECT p.delivery,p.link,d.account,{marked} FROM feedback_publication p
                JOIN manual_delivery d ON d.id=p.delivery WHERE d.platform=?""", (platform,),
        )
        return any(
            delivery != except_delivery and (owner if practice else None) == rehearsal_account
            and self.work_key(platform, link) == work_key
            for delivery, link, owner, practice in links
        )

    def _claimed_by_operation(self, db, platform, work_key):
        return any(self.work_key(platform, row[0]) == work_key for row in db.execute(
            "SELECT link FROM feedback_operation_publication WHERE link=? OR json_extract(body,'$.platform')=?",
            (work_key, platform),
        ))

    def publish(self, account, req):
        payload = req.model_dump(mode="json")
        payload["observedAt"] = utc(req.observedAt)
        signature = checksum(payload)
        with self.db() as db:
            old = db.execute(
                "SELECT signature,body FROM feedback_publication WHERE account=? AND key=?",
                (account, req.snapshotKey),
            ).fetchone()
            if old:
                if old["signature"] != signature:
                    raise HTTPException(409, "快照来源编号已用于不同内容")
                return json.loads(old["body"])
            record = self.deliveries.view(
                db, self.deliveries.row(db, str(req.deliveryId), account)
            )
            if record.get("simulation") and req.source != "simulation":
                raise HTTPException(409, "这份交付仅用于演练，不能登记实际作品快照")
            if not record["manualConfirmed"] or not record["workLink"]:
                raise HTTPException(
                    409, "需先确认人工发表并补齐作品链接，交接包不能充当发表依据"
                )
            work_key = self.work_key(record["platform"], record["workLink"])
            practice = account if record.get("simulation") else None
            if not practice and self._claimed_by_operation(db, record["platform"], work_key):
                raise HTTPException(409, "此作品已关联平台原发布操作，请从该作品快照记录观察")
            if self._claimed_by_delivery(db, record["platform"], work_key, str(req.deliveryId), rehearsal_account=practice):
                raise HTTPException(409, "本号演练链接已归属另一交付" if practice else "同一实际链接已归属其他交付，请先核查")
            original = next(f["sha256"] for f in record["files"] if f["key"] == "body")
            pid = str(uuid4())
            fields = (
                "accountId",
                "accountName",
                "workId",
                "versionId",
                "reviewId",
                "platform",
                "bindingGeneration",
                "deliveryId",
                "workLink",
            )
            body = {
                **{k: record[k] for k in fields},
                "publicationId": pid,
                "snapshotKey": req.snapshotKey,
                "deliveredTitle": record["title"],
                "deliveredBodySha256": original,
                "actualTitle": record["title"]
                if req.sameAsDelivered
                else req.actualTitle,
                "actualBodySha256": original
                if req.sameAsDelivered
                else sha256(req.actualText.encode()).hexdigest(),
                "actualText": req.actualText or None,
                "sameAsDelivered": req.sameAsDelivered,
                "source": req.source,
                "evidence": req.evidence,
                "observedAt": utc(req.observedAt),
                "recordedAt": now(),
                "basis": "本地演练" if req.source == "simulation" else "人工发表声明",
                "platformVerification": None if req.source == "simulation" else record["platformVerification"],
            }
            db.execute(
                "INSERT INTO feedback_publication VALUES(?,?,?,?,?,?,?)",
                (
                    pid,
                    account,
                    req.snapshotKey,
                    str(req.deliveryId),
                    record["workLink"],
                    signature,
                    encoded(body),
                ),
            )
            return body

    def publish_manuscript(self, account, snapshot, verify):
        """Called with the manuscript revision locked. The source and link are immutable."""
        variant = snapshot["manuscriptVariantId"]
        revision = snapshot["manuscriptRevision"]
        platform = snapshot["platform"]
        practice = account if snapshot["source"] == "simulation" else None
        key = self.work_key(platform, snapshot["workLink"])
        with self.db() as db:
            old = db.execute("SELECT body FROM feedback_manuscript_publication WHERE account=? AND variant=? AND revision=?",
                             (account, variant, revision)).fetchone()
            if old:
                saved = json.loads(old[0])
                if any(saved.get(k) != value for k, value in snapshot.items()):
                    raise HTTPException(409, "本版本已按另一份声明登记，请查看原快照")
                return saved
            if ((not practice and self._claimed_by_operation(db, platform, key))
                    or self._claimed_by_delivery(db, platform, key, rehearsal_account=practice)):
                raise HTTPException(409, "此链接已有作品快照，请打开原作品记录反馈")
            pid, stamp = str(uuid4()), now()
            body = {**snapshot, "publicationId": pid, "deliveryId": None, "workId": None, "versionId": None,
                    "observedAt": stamp, "recordedAt": stamp, "platformVerification": None,
                    "basis": "本地演练" if practice else "日历人工声明，平台未核验"}
            db.execute("INSERT INTO feedback_manuscript_publication VALUES(?,?,?,?,?,?,?,?)",
                       (pid, account, variant, revision, practice or "", platform, key, encoded(body)))
            verify()
            return body

    def publish_operation(self, account, source):
        if (source.get("simulation") or source.get("source") == "simulation" or source.get("mode") == "simulation"
                or source.get("accountId") != account):
            raise HTTPException(409, "只能关联本账号的真实平台发布回执")
        signature = checksum(source)
        with self.db() as db:
            old = db.execute("SELECT account,signature,body FROM feedback_operation_publication WHERE operation=?",
                             (source["operationId"],)).fetchone()
            if old:
                saved = json.loads(old["body"])
                if (source["platform"] == "wechat-oa" and saved.get("platform") == "wechat-oa"
                        and source["bindingGeneration"] > saved["bindingGeneration"]):
                    # A new verified read is a new inbox envelope, not another publication.
                    signature = checksum({**source, **{k: saved[k] for k in (
                        "bindingGeneration", "observedAt", "readbackSha256",
                    )}})
                if old["account"] != account or old["signature"] != signature:
                    raise HTTPException(409, "原发布操作已关联，且与当前核对结果不一致")
                return saved
            if source["platform"] == "wechat-oa" and db.execute(
                "SELECT 1 FROM feedback_operation_publication WHERE account=? "
                "AND json_extract(body,'$.platform')='wechat-oa' AND json_extract(body,'$.platformWorkId')=?",
                (account, source["platformWorkId"]),
            ).fetchone():
                raise HTTPException(409, "此公众号作品编号已关联原操作，请打开已有作品")
            work_key = self.work_key(source["platform"], source["workLink"])
            if (self._claimed_by_operation(db, source["platform"], work_key)
                    or self._claimed_by_delivery(db, source["platform"], work_key)):
                raise HTTPException(409, "此作品已经存在快照，请从原快照记录观察")
            pid = str(uuid4())
            body = {**source, "publicationId": pid, "workId": None, "versionId": None, "deliveryId": None,
                    "reviewId": None, "actualText": None, "actualBodySha256": None, "sameAsDelivered": False,
                    "source": "import", "basis": "平台发布回执", "recordedAt": now()}
            from .feedback_reconciliation import freeze_plan
            if source["platform"] == "wechat-oa":
                body.update(basis="公众号历史发表记录", sameAsDelivered=None)
            body.pop("windowPlan", None)
            if body.get("publishedAt"):
                body["windowPlan"] = freeze_plan(self.directory, account)
            db.execute("INSERT INTO feedback_operation_publication VALUES(?,?,?,?,?,?)",
                       (pid, account, source["operationId"], work_key, signature, encoded(body)))
            return body

    @staticmethod
    def calculate(definition, items, *, legacy=False):
        known = [r for r in items if r["value"] is not None]
        if definition["aggregation"] == "pooled_percent":
            known = [r for r in known if r["denominatorValue"] is not None]
            denominator = sum(r["denominatorValue"] for r in known) if known or legacy else None
            value = (
                100 * sum(r["value"] for r in known) / denominator
                if denominator
                else None
            )
        else:
            denominator = len(items)
            value = sum(r["value"] for r in known) if known else None
        return {
            "value": value,
            "known": len(known),
            "included": len(items),
            "missing": len(items) - len(known),
            "coverage": len(known) / len(items) if items else None,
            "denominator": denominator,
            "interpretation": "描述性观察；现有样本不支持因果归因",
        }

    @staticmethod
    def previous_report(db, account, key, legacy_key, basis):
        previous = db.execute(
            "SELECT id,version FROM feedback_report WHERE account=? AND key=? ORDER BY version DESC LIMIT 1",
            (account, key),
        ).fetchone()
        if previous:
            return previous
        # Pre-isolation reports can contain both classes. Link only an unmixed predecessor.
        sources = None
        for row in db.execute(
            "SELECT id,version,body FROM feedback_report WHERE account=? AND key=? ORDER BY version DESC",
            (account, legacy_key),
        ):
            if sources is None:
                sources = dict(db.execute(
                    "SELECT id,json_extract(body,'$.source') FROM feedback_publication WHERE account=?", (account,)
                ))
            if report_basis(json.loads(row["body"])["inputManifest"], sources) == basis:
                return row
        return None

    @staticmethod
    def paired_result(metric, items, companions):
        """Use only complete pairs for the same snapshot. Preserve missing and zero separately."""
        other = PAIR[metric]
        rows = {r["publicationId"]: r for r in companions}
        result = []
        for item in items:
            pid = item["publicationId"]
            peer = rows.get(pid, {})
            values = {metric: item["value"], other: peer.get("value")}
            roi = "cost_fen" in values
            base = values["cost_fen" if roi else "plays"]
            count = values["revenue_fen" if roi else "work_likes"]
            percent = None
            if base and count is not None:
                percent = 100 * (count - base if roi else count) / base
            result.append(dict(publicationId=pid, kind="roi" if roi else "like_rate", base=base,
                               count=count, percent=percent, peerId=peer.get("observationId")))
        return result

    def report(self, db, account, key, legacy_key, changed, current):
        basis = changed["observationBasis"]
        latest = [current[k] for k in sorted(current) if k[0] == basis]
        items = [item for _, item in latest]
        refs = [
            {
                "observationId": i["observationId"],
                "eventId": i["eventId"],
                "revision": i["revision"],
                "sha256": digest,
                "publicationId": i["publicationId"],
                "publicationSha256": i.get("publicationSha256"),
                "versionId": i.get("versionId"),
                "deliveryId": i.get("deliveryId"),
                "workId": i.get("workId"),
                "source": i["source"],
                "supersedes": i.get("supersedes", ""),
                "evidence": i["evidence"],
            }
            for digest, i in latest
        ]
        previous = self.previous_report(db, account, key, legacy_key, basis)
        from .feedback_inbox import DEFINITIONS
        definition = {**(METRICS | DEFINITIONS)[changed["metric"]], "metric": changed["metric"]}
        if changed.get("collector"):
            definition.update(bindingGeneration=changed["collector"]["bindingGeneration"],
                              observedAt=changed["observedAt"])
        if (
            changed["scope"] == "account"
            and definition["aggregation"] not in ("pooled_percent", "point")
        ):
            definition["denominator"] = "具名账号"
        manifest = {
            "definition": definition,
            "observationBasis": basis,
            "scope": changed["scope"],
            "accountId": account,
            "windowStart": changed["windowStart"],
            "windowEnd": changed["windowEnd"],
            "inputs": refs,
        }
        metric = changed["metric"]
        companions = []
        if metric in PAIR and changed["scope"] == "work":
            legacy = checksum([account, "work", PAIR[metric], changed["windowStart"], changed["windowEnd"]])
            peers = latest_observations(db, account, (checksum([legacy, basis]), legacy))
            manifest["pairedInputs"] = []
            manifest["pairVersion"] = 1
            for item in items:
                position = observation_position({**item, "metric": PAIR[metric]}, basis)
                if position in peers:
                    digest, peer = peers[position]
                    if peer["publicationId"] == item["publicationId"]:
                        companions.append(peer)
                        manifest["pairedInputs"].append(dict(observationId=peer["observationId"], sha256=digest))
        rid = str(uuid4())
        version = previous["version"] + 1 if previous else 1
        result = {
            "reportId": rid,
            "observationBasis": basis,
            "version": version,
            "previousReportId": previous["id"] if previous else None,
            "changedByEvent": changed["eventId"],
            "reason": changed["reason"] or "首版观察",
            "createdAt": now(),
            "inputManifest": manifest,
            "inputManifestSha256": checksum(manifest),
            "result": self.calculate(definition, items),
        }
        if "pairedInputs" in manifest:
            result["paired"] = self.paired_result(metric, items, companions)
        db.execute(
            "INSERT INTO feedback_report VALUES(?,?,?,?,?)",
            (rid, account, key, version, encoded(result)),
        )
        return result

    def observe(self, account, req, *, delivery_id=None):
        with self.db() as db:
            return self._observe(db, account, req, delivery_id=delivery_id)

    def import_observations(self, account, observations, *, delivery_id=None):
        with self.db() as db:
            results = []
            for obs in observations:
                if str(obs.accountId) != account:
                    raise HTTPException(403, "文件包含其他账号的观察，整批未导入")
                results.append(self._observe(db, account, obs, delivery_id=delivery_id))
        return {
            "accepted": sum(not r["duplicate"] for r in results),
            "duplicates": sum(r["duplicate"] for r in results),
            "reportIds": [r["report"]["reportId"] for r in results if r["report"]],
        }

    def _observe(self, db, account, req, *, delivery_id=None, defer_report=False, import_context=None):
        publication = None
        if delivery_id is not None:
            if req.scope == "work":
                publication = self.publication(db, account, req.publicationId)
            if publication is None or publication["deliveryId"] != str(delivery_id):
                raise HTTPException(409, "交付卡片只能录入或导入本次交付的作品观察。")
        payload = req.model_dump(mode="json")
        for field in ("windowStart", "windowEnd", "observedAt", "sourceReceivedAt"):
            value = getattr(req, field)
            payload[field] = utc(value) if value else None
        signature = checksum(payload)
        previous = db.execute(
            "SELECT * FROM feedback_observation WHERE account=? AND event=?",
            (account, req.eventId),
        ).fetchone()
        if previous:
            body = json.loads(previous["body"])
            if body["inputSignature"] != signature:
                raise HTTPException(409, "同一来源事件编号的内容不一致")
            return {"observation": body, "duplicate": True, "report": None}
        if publication is None:
            publication = (
                self.publication(db, account, req.publicationId)
                if req.publicationId
                else {}
            )
        if publication.get("manuscriptId") and self.directory.get(account)["bindingGeneration"] != publication["bindingGeneration"]:
            raise HTTPException(409, "原稿账号绑定已变化，仅可回看原快照")
        legacy_key = checksum(
            [
                account,
                req.scope,
                req.metric,
                payload["windowStart"],
                payload["windowEnd"],
            ]
        )
        position = observation_position(
            {**payload, "deliveryId": publication.get("deliveryId")}, publication.get("source")
        )
        basis = position[0]
        generation = (import_context or {}).get("collector", {}).get("bindingGeneration")
        if generation is not None:
            legacy_key = checksum([legacy_key, generation])
        key = checksum([legacy_key, basis])
        series = checksum([account, *position] if generation is None else [account, generation, *position])
        current = latest_observations(db, account, (key, legacy_key))
        latest = current[position][1] if position in current else None
        if latest and req.scope == "unmapped" and db.execute(
            "SELECT 1 FROM feedback_observation WHERE account=? AND event=?",
            (account, "mapped-" + latest["observationId"]),
        ).fetchone():
            raise HTTPException(409, "原记录已映射，请在对应作品的最新观察上更正")
        if latest and (
            req.revision != latest["revision"] + 1 or req.supersedes != latest["eventId"]
        ):
            raise HTTPException(409, "该窗口已有观察，请从最新来源事件追加更正")
        if not latest and req.revision != 1:
            raise HTTPException(409, "缺少被更正的原始版本，请先导入首版")
        oid = str(uuid4())
        body = {
            **payload,
            **(import_context or {}),
            "observationId": oid,
            "observationBasis": basis,
            "recordedAt": now(),
            "inputSignature": signature,
            "publicationSha256": checksum(publication) if publication else None,
            "workId": publication.get("workId"),
            "versionId": publication.get("versionId"),
            "deliveryId": publication.get("deliveryId"),
            "workLink": publication.get("workLink"),
        }
        digest = checksum(body)
        db.execute(
            "INSERT INTO feedback_observation VALUES(?,?,?,?,?,?,?,?)",
            (
                oid,
                account,
                req.eventId,
                series,
                req.revision,
                key,
                encoded(body),
                digest,
            ),
        )
        report = None
        if not defer_report and req.scope != "unmapped":
            current[position] = (digest, body)
            report = self.report(db, account, key, legacy_key, body, current)
        return {"observation": body, "duplicate": False, "report": report}

    def reproduce(self, account, rid):
        with self.db() as db:
            return self.reproduce_in(db, account, rid)

    @staticmethod
    def reproduce_in(db, account, rid):
        """Historical replay never substitutes later observations or current publication content."""
        row = db.execute(
            "SELECT body FROM feedback_report WHERE account=? AND id=?",
            (account, str(rid)),
        ).fetchone()
        if not row:
            raise HTTPException(404, "当前账号没有此报告版本")
        report = json.loads(row[0])
        manifest = report["inputManifest"]
        if checksum(manifest) != report["inputManifestSha256"]:
            raise HTTPException(409, "报告输入清单摘要不符")
        items = []
        for ref in manifest["inputs"] + manifest.get("pairedInputs", []):
            orig = db.execute(
                "SELECT body FROM feedback_observation WHERE id=? AND account=?",
                (ref["observationId"], account),
            ).fetchone()
            if not orig or checksum(json.loads(orig[0])) != ref["sha256"]:
                raise HTTPException(409, "冻结的原始输入缺失或摘要不符")
            if (
                ref.get("publicationSha256")
                and checksum(Feedback.publication(db, account, ref["publicationId"]))
                != ref["publicationSha256"]
            ):
                raise HTTPException(409, "报告引用的实际作品快照摘要不符")
            items.append(json.loads(orig[0]))
        if "pairedInputs" in manifest:
            n = len(manifest["inputs"])
            items, companions = items[:n], items[n:]
            paired = Feedback.paired_result(manifest["definition"]["metric"], items, companions)
            if paired != report.get("paired"):
                raise HTTPException(409, "同窗比率复算与历史结果不一致")
        result = Feedback.calculate(manifest["definition"], items, legacy="observationBasis" not in manifest)
        if result != report["result"]:
            raise HTTPException(409, "按原清单重算与历史结果不一致")
        return {"report": report, "reproduced": result, "verified": True}

    @staticmethod
    def current_work_report(db, account, rid, pid, generation, expected_digest=None):
        """Reproduce the pinned report, then check its live series before new use."""
        report = Feedback.reproduce_in(db, account, rid)["report"]
        manifest = report["inputManifest"]
        if (report["reportId"] != str(rid) or manifest["accountId"] != account or manifest["scope"] != "work"
                or expected_digest is not None and report["inputManifestSha256"] != expected_digest):
            raise HTTPException(409, "作品报告与原引用不一致，请核对来源")
        sources = {}
        for item in manifest["inputs"]:
            pub = Feedback.publication(db, account, item["publicationId"])
            if pub.get("accountId") != account or pub.get("bindingGeneration") != generation:
                raise HTTPException(409, "报告中的作品账号或绑定代次已变化，请按当前账号重新核对")
            sources[item["publicationId"]] = pub["source"]
        if str(pid) not in sources:
            raise HTTPException(409, "所选作品不在来源报告的冻结输入中")
        basis = report_basis(manifest, sources)
        if basis not in ("observed", "simulation"):
            raise HTTPException(409, "旧报告混合演练与实际样本，请按各自口径重新核对")
        legacy = checksum([account, "work", manifest["definition"]["metric"],
                           manifest["windowStart"], manifest["windowEnd"]])
        key = checksum([legacy, basis])
        head = Feedback.previous_report(db, account, key, legacy, basis)
        latest = latest_observations(db, account, (key, legacy))
        current = {(item["observationId"], digest) for position, (digest, item) in latest.items() if position[0] == basis}
        pinned = {(item["observationId"], item["sha256"]) for item in manifest["inputs"]}
        if not head or head["id"] != str(rid) or current != pinned or len(pinned) != len(manifest["inputs"]):
            raise HTTPException(409, "报告已有更新，请选择最新窗口版本，原报告仍可复算")
        return report, basis

    def record_zhihu_read(self, account, generation, article_id, source_url, observed_at, rows):
        """Record trusted reader evidence without retaining names or comment text."""
        canonical = f"https://zhuanlan.zhihu.com/p/{article_id}"
        if source_url != canonical:
            raise HTTPException(422, "知乎评论读取来源须为文章标准链接")
        observed_at = utc(
            datetime.fromisoformat(observed_at) if isinstance(observed_at, str) else observed_at
        )
        comments = {}
        conflicts = set()
        for row in rows:
            comment_id = zhihu_comment_id(row.get("id"))
            content = row.get("content")
            if comment_id is None or not isinstance(content, str):
                continue
            digest = zhihu_text_digest(content)
            if comments.setdefault(comment_id, digest) != digest:
                conflicts.add(comment_id)
        for comment_id in conflicts:
            del comments[comment_id]
        with running_writer(self.directory.root), self.db() as db:
            self.directory.zhihu_comment_scope(account, generation, article_id)
            publications = []
            simulated = rehearsal_deliveries(db, account)
            for row in db.execute(
                "SELECT body FROM feedback_publication WHERE account=? ORDER BY rowid DESC",
                (account,),
            ):
                publication = json.loads(row["body"])
                if publication.get("deliveryId") not in simulated and matches_zhihu_article(publication, generation, article_id):
                    publications.append({
                        "publicationId": publication["publicationId"],
                        "actualTitle": publication["actualTitle"],
                    })
            read_id = str(uuid4())
            db.execute(
                "INSERT INTO feedback_zhihu_read VALUES(?,?,?,?,?,?,?,?)",
                (read_id, account, generation, article_id, canonical, observed_at,
                 encoded([item["publicationId"] for item in publications]), encoded(comments)),
            )
            return {"readId": read_id, "publications": publications}

    def zhihu_question(self, account, req):
        comment_id = zhihu_comment_id(req.commentId)
        if not comment_id or not req.text.strip():
            raise HTTPException(422, "请选择一条有编号和正文的知乎评论")
        digest = zhihu_text_digest(req.text)
        publication_id = str(req.publicationId)
        with running_writer(self.directory.root), self.db() as db:
            read = db.execute(
                "SELECT * FROM feedback_zhihu_read WHERE id=? AND account=?",
                (str(req.readId), account),
            ).fetchone()
            if read is None:
                raise HTTPException(404, "当前账号没有此知乎评论读取记录")
            self.directory.zhihu_comment_scope(account, read["generation"], read["article"])
            pub = self.publication(db, account, publication_id)
            if (publication_id not in json.loads(read["publications"])
                    or not matches_zhihu_article(pub, read["generation"], read["article"])):
                raise HTTPException(409, "知乎评论与此实际作品的文章或绑定代次不一致")
            if json.loads(read["comments"]).get(comment_id) != digest:
                raise HTTPException(409, "评论编号或原文与知乎读取记录不一致")
            proof = {
                "readId": read["id"],
                "bindingGeneration": read["generation"],
                "articleId": read["article"],
                "sourceUrl": read["source_url"],
                "observedAt": read["observed"],
                "commentId": comment_id,
                "textSha256": digest,
            }
            key = "zhihu:" + checksum([publication_id, read["article"], comment_id])
            payload = {
                "accountId": account,
                "publicationId": publication_id,
                "questionKey": key,
                "text": req.text,
                "observedAt": read["observed"],
                "source": "import",
                "evidence": f'{read["source_url"]} · 知乎评论 {comment_id} · 读取记录 {read["id"]}',
                "zhihuSource": proof,
            }
            signature = checksum([key, digest, read["generation"]])
            return self._record_question(db, account, pub, payload, signature)

    def question(self, account, req):
        payload = req.model_dump(mode="json")
        payload["observedAt"] = utc(req.observedAt)
        with self.db() as db:
            pub = self.publication(db, account, req.publicationId)
            if not pub.get("workId"):
                raise HTTPException(409, "原发布操作尚无创意工作，不能从此快照登记读者问题")
            if pub.get("source") == "simulation" and req.source != "simulation":
                raise HTTPException(409, "演练快照仅可登记演练问题")
            return self._record_question(db, account, pub, payload, checksum(payload))

    @staticmethod
    def _record_question(db, account, pub, payload, signature):
        old = db.execute(
            "SELECT * FROM feedback_question WHERE account=? AND key=?",
            (account, payload["questionKey"]),
        ).fetchone()
        if old:
            if old["signature"] != signature:
                raise HTTPException(409, "同一读者问题编号已有不同原文")
            return {
                **json.loads(old["body"]),
                "disposition": json.loads(old["disposition"]) if old["disposition"] else None,
            }
        qid = str(uuid4())
        body = {
            **payload,
            "questionId": qid,
            "workId": pub["workId"],
            "versionId": pub["versionId"],
            "deliveryId": pub["deliveryId"],
            "workLink": pub["workLink"],
            "recordedAt": now(),
        }
        db.execute(
            "INSERT INTO feedback_question VALUES(?,?,?,?,?,?,NULL)",
            (qid, account, payload["questionKey"], payload["publicationId"], signature, encoded(body)),
        )
        return {**body, "disposition": None}

    def route(self, account, qid, req):
        with self.db() as db:
            found = db.execute(
                "SELECT * FROM feedback_question WHERE id=? AND account=?",
                (str(qid), account),
            ).fetchone()
            if not found:
                raise HTTPException(404, "当前账号没有此读者问题")
            if found["disposition"]:
                saved = json.loads(found["disposition"])
                if (saved["action"], saved["actor"], saved["reason"]) != (
                    req.action,
                    req.actor,
                    req.reason,
                ):
                    raise HTTPException(409, "此问题已有其他处置")
                return saved
            q = json.loads(found["body"])
            source = self.publication(db, account, q["publicationId"])
            simulated = "simulation" in (source.get("source"), q["source"])
            work = q["workId"]
            campaign = db.execute(
                "SELECT campaign FROM work_ref WHERE id=?", (work,)
            ).fetchone()[0]
            sid = str(uuid4())
            key = "feedback-question:" + str(qid)
            wid = work if req.action == "continue" else None
            signal = {
                "source": "reply",
                "key": key,
                "revision": 1,
                "observed": q["observedAt"],
                "evidence": q["text"],
                **({"simulation": True} if simulated else {}),
                "sourceDescription": q["source"]
                + " · "
                + q["evidence"]
                + " · "
                + q["workLink"],
                "purpose": "research",
                "gap": "",
                "counterexample": "",
                "publicationId": q["publicationId"],
                "sourceWork": work,
            }
            db.execute(
                "INSERT INTO signal VALUES(?,?,?,?,?,NULL)",
                (sid, "reply", key, campaign, wid),
            )
            db.execute(
                "INSERT INTO revision VALUES(?,?,?,?)", (sid, 1, encoded(stored_signal_revision(signal)), now())
            )
            opportunity = None
            if req.action == "opportunity":
                opportunity = str(uuid4())
                db.execute(
                    "INSERT INTO opportunity(id,signal) VALUES(?,?)", (opportunity, sid)
                )
            result = {
                "questionId": str(qid),
                **({"simulation": True} if simulated else {}),
                "accountId": account,
                "publicationId": q["publicationId"],
                "sourceWorkId": work,
                "workId": wid,
                "campaignId": campaign,
                "signalId": sid,
                "opportunityId": opportunity,
                "action": req.action,
                "actor": req.actor,
                "reason": req.reason,
                "recordedAt": now(),
            }
            db.execute(
                "UPDATE feedback_question SET disposition=? WHERE id=?",
                (encoded(result), str(qid)),
            )
            return result

    def calendar(self, account, *, reconciliation=False):
        """A calendar visit must not initialize a ledger or retrieve whole reports and copy."""
        with readonly(self.directory.root / "signals.sqlite3") as db:
            if db is None:
                return {"publications": [], "simulations": [], "observations": [], "pending": []}
            db.execute("BEGIN")

            def project(table, fields):
                if not has_table(db, table):
                    return []
                columns = ",".join(f"json_extract(body,'$.{k}') AS {k}" for k in fields.split())
                return [dict(row) for row in db.execute(
                    f"SELECT {columns} FROM {table} WHERE account=? ORDER BY rowid DESC", (account,)
                ) if row["accountId"] == account]

            fields = "accountId publicationId deliveryId versionId actualTitle operationId bindingGeneration source publishedAt manuscriptId manuscriptRevision"
            if reconciliation:
                fields += " observedAt windowPlan"
            publications = project("feedback_publication", fields) + project("feedback_operation_publication", fields)
            publications += project("feedback_manuscript_publication", fields)
            rehearsals = rehearsal_deliveries(db, account)
            actual = [p for p in publications if p["source"] in ("manual", "import") and p["deliveryId"] not in rehearsals]
            simulated = [p for p in publications if p["source"] == "simulation"]
            if has_table(db, "feedback_publication_time"):
                times = dict(db.execute("SELECT subject,json_extract(body,'$.publishedAt') "
                                        "FROM feedback_publication_time WHERE account=? ORDER BY revision", (account,)))
                for pub in actual:
                    pub["publishedAt"] = times.get(self.time_key(pub), pub["publishedAt"])
                for pub in simulated:
                    pub.pop("publishedAt", None)
                    pub["simulatedAt"] = times.get(self.time_key(pub))
            if reconciliation:
                plans = {}
                if has_table(db, "feedback_publication_time"):
                    plans = dict(db.execute("SELECT subject,json_extract(body,'$.windowPlan') "
                                            "FROM feedback_publication_time WHERE account=? ORDER BY revision", (account,)))
                for pub in actual + simulated:
                    raw = plans.get(self.time_key(pub), pub.get("windowPlan"))
                    pub["windowPlan"] = json.loads(raw) if raw else None
            observations = project("feedback_observation", "accountId publicationId deliveryId scope source observationBasis "
                                   "metric value denominatorValue revision windowStart windowEnd observedAt"
                                   + (" eventId recordedAt sourceReceivedAt missingReason" if reconciliation else ""))
            if reconciliation:
                return {"publications": actual, "simulations": simulated, "observations": observations}
            mapped = {p["deliveryId"] for p in actual} | {p["deliveryId"] for p in simulated if p["deliveryId"] in rehearsals}
            pending = []
            if all(has_table(db, name) for name in ("manual_delivery", "manual_delivery_event", "work_ref", "allocation_work")):
                for row in db.execute("""
                    SELECT d.id deliveryId,d.version versionId,d.work workId,d.generation bindingGeneration,
                           w.campaign campaignId,json_extract(d.manifest,'$.title') title,e.action,length(e.link)>0 linked
                    FROM manual_delivery d JOIN allocation_work a ON a.id=d.work AND a.account=d.account
                    JOIN work_ref w ON w.id=d.work
                    LEFT JOIN manual_delivery_event e ON e.seq=(
                        SELECT seq FROM manual_delivery_event WHERE delivery=d.id
                        ORDER BY action='confirm' DESC,seq DESC LIMIT 1)
                    WHERE d.account=? ORDER BY d.rowid DESC""", (account,)):
                    if row["deliveryId"] not in mapped and row["campaignId"]:
                        pending.append({**dict(row), "simulation": row["deliveryId"] in rehearsals})
            return {"publications": actual, "simulations": simulated, "observations": observations, "pending": pending}

    def overview(self, account):
        with self.db() as db:
            deliveries = [
                self.deliveries.view(db, r)
                for r in db.execute(
                    "SELECT * FROM manual_delivery WHERE account=? ORDER BY rowid DESC",
                    (account,),
                )
            ]

            def bodies(table):
                return [
                    json.loads(r[0])
                    for r in db.execute(
                        f"SELECT body FROM {table} WHERE account=? ORDER BY rowid DESC",
                        (account,),
                    )
                ]

            questions = [
                {
                    **json.loads(r["body"]),
                    "disposition": json.loads(r["disposition"])
                    if r["disposition"]
                    else None,
                }
                for r in db.execute(
                    "SELECT body,disposition FROM feedback_question WHERE account=? ORDER BY rowid DESC",
                    (account,),
                )
            ]
            publications = bodies("feedback_publication") + bodies("feedback_operation_publication")
            publications += bodies("feedback_manuscript_publication")
            times = {}
            for row in db.execute("SELECT subject,body FROM feedback_publication_time WHERE account=? ORDER BY revision DESC", (account,)):
                times.setdefault(row["subject"], []).append(json.loads(row["body"]))
            rehearsals = {row["deliveryId"] for row in deliveries if row.get("simulation")}
            for pub in publications:
                if pub.get("deliveryId") in rehearsals and pub.get("source") != "simulation":
                    raise HTTPException(409, "演练交付与原作品快照标记不一致，暂停展示，请核对原交付")
                history = times.get(self.time_key(pub))
                if pub.get("source") == "simulation":
                    pub.pop("publishedAt", None)
                    if history:
                        pub.update(simulatedAt=history[0]["publishedAt"], timeHistory=history)
                elif history and pub.get("source") in ("manual", "import"):
                    pub.update(publishedAt=history[0]["publishedAt"], timeHistory=history)
            sources = {p["publicationId"]: p.get("source") for p in publications}
            reports = bodies("feedback_report")
            for report in reports:
                report["observationBasis"] = report_basis(report["inputManifest"], sources)
            return {
                "accountId": account,
                "metrics": METRICS,
                "deliveries": deliveries,
                "publications": sorted(
                    publications,
                    key=lambda value: value.get("recordedAt") or "", reverse=True,
                ),
                "observations": bodies("feedback_observation"),
                "reports": reports,
                "questions": questions,
            }


def routes(directory, verified_operation=None, normalize_work_link=None):
    router = APIRouter(prefix="/api/feedback")
    store = Feedback(directory, normalize_work_link)

    def actor(request, expected=None):
        account = selected_account(directory, request)
        if not account or expected and account != str(expected):
            raise HTTPException(403, "请先进入对应经营账号")
        return account

    from . import feedback_inbox, feedback_reconciliation
    from .feedback_import import ImportSheet, Mapping, assign, import_sheet

    def verify(request, account, generation):
        actor(request, account)
        if directory.get(account)["bindingGeneration"] != generation:
            raise HTTPException(409, "账号已改绑，请重新打开反馈")

    from . import feedback_attribution, feedback_pages, feedback_skills
    feedback_skills.routes(router, store, actor, verify)
    feedback_attribution.routes(router, store, actor, verify)
    feedback_pages.routes(router, store, actor, verify)

    @router.get("")
    def listing(request: Request):
        account = actor(request)
        selected = directory.get(account)
        view = store.overview(account)
        verify(request, account, selected["bindingGeneration"])
        return {**view, "platform": selected.get("platform"), "metrics": METRICS | feedback_inbox.DEFINITIONS,
                "bindingGeneration": selected["bindingGeneration"], "accountName": selected["displayName"]}

    @router.get("/inbox")
    def receipts(request: Request, accountId: UUID, generation: int):
        account = actor(request, accountId)
        verify(request, account, generation)
        result = feedback_inbox.listing(directory, account, generation)
        result["reconciliation"] = feedback_reconciliation.project(
            store.calendar(account, reconciliation=True), generation, result["policy"]
        )
        verify(request, account, generation)
        return result

    @router.post("/inbox/process")
    def process(req: feedback_inbox.Process, request: Request):
        account = actor(request, req.accountId)
        return feedback_inbox.process(store, req, lambda: verify(request, account, req.bindingGeneration),
                                      verified_operation)

    @router.post("/observations/table")
    def table(req: ImportSheet, request: Request, deliveryId: UUID | None = None):
        account = actor(request, req.accountId)
        verify(request, account, req.bindingGeneration)
        return import_sheet(store, account, req, deliveryId, lambda: verify(request, account, req.bindingGeneration))

    @router.post("/observations/assign")
    def mapping(req: Mapping, request: Request):
        account = actor(request, req.accountId)
        verify(request, account, req.bindingGeneration)
        return assign(store, account, req, lambda: verify(request, account, req.bindingGeneration))

    @router.get("/calendar")
    def calendar(request: Request, accountId: UUID, generation: int):
        account = actor(request, accountId)
        if directory.get(account)["bindingGeneration"] != generation:
            raise HTTPException(409, "账号已改绑，请刷新日历")
        view = store.calendar(account)
        if actor(request, accountId) != account or directory.get(account)["bindingGeneration"] != generation:
            raise HTTPException(409, "账号绑定已变化，请刷新日历")
        return {"accountId": account, "generation": generation, **view}

    @router.post("/publications")
    def publish(req: Publication, request: Request):
        return store.publish(actor(request, req.accountId), req)

    @router.post("/publications/time")
    def record_time(req: PublicationTime, request: Request):
        return store.record_time(actor(request, req.accountId), req)

    @router.post("/publications/simulation-time")
    def simulation_time(req: PublicationTime, request: Request):
        return store.record_time(actor(request, req.accountId), req, simulation=True)

    @router.post("/publications/from-operation")
    def publish_operation(req: OperationPublication, request: Request):
        account = actor(request, req.accountId)
        if verified_operation is None:
            raise HTTPException(409, "当前实例无法核对原发布操作")
        if req.bindingGeneration is not None:
            verify(request, account, req.bindingGeneration)
        source = verified_operation(account, req.operationId)
        if (source.get("accountId") != account or source.get("operationId") != req.operationId
                or source.get("platform") != directory.get(account)["platform"]
                or source.get("platformVerification") != "verified" or source.get("simulation")):
            raise HTTPException(409, "请先核对同号平台原回执")
        generation = source["bindingGeneration"]
        if req.bindingGeneration is not None and req.bindingGeneration != generation:
            raise HTTPException(409, "核对期间账号已改绑，请重新打开反馈")
        verify(request, account, generation)
        with directory.db() as db:
            db.execute("BEGIN IMMEDIATE")
            key = feedback_inbox.receive(db, account, generation, "publication-receipt", req.operationId, source)
        command = feedback_inbox.Process(accountId=account, bindingGeneration=generation, receiptId=key)
        outcome = feedback_inbox.process(store, command, lambda: verify(request, account, generation), verified_operation)
        with store.db() as db:
            return store.publication(db, account, outcome["publicationId"])

    @router.get("/publications/{pid}")
    def publication(pid: UUID, request: Request):
        with store.db() as db:
            return store.publication(db, actor(request), pid)

    @router.post("/observations")
    def observe(req: Observation, request: Request, deliveryId: UUID | None = None,
                generation: int | None = None, reconciliationTask: str | None = None):
        account = actor(request, req.accountId)
        if generation is not None:
            verify(request, account, generation)
        if reconciliationTask is not None:
            with store.db() as db:
                feedback_reconciliation.verify_window(store, db, account, generation, reconciliationTask, req)
                result = store._observe(db, account, req, delivery_id=deliveryId)
                verify(request, account, generation)
                return result
        return store.observe(account, req, delivery_id=deliveryId)

    @router.post("/observations/import")
    def import_batch(req: ImportBatch, request: Request, deliveryId: UUID | None = None):
        return store.import_observations(
            actor(request, req.accountId), req.observations, delivery_id=deliveryId
        )

    @router.get("/reports/{rid}/reproduce")
    def reproduce(rid: UUID, request: Request):
        return store.reproduce(actor(request), rid)

    @router.post("/questions")
    def question(req: Question, request: Request):
        return store.question(actor(request, req.accountId), req)

    @router.post("/zhihu-questions")
    def zhihu_question(req: ZhihuQuestion, request: Request):
        return store.zhihu_question(actor(request), req)

    @router.post("/questions/{qid}/route")
    def route(qid: UUID, req: Disposition, request: Request):
        return store.route(actor(request, req.accountId), qid, req)

    from . import feedback_learning
    feedback_learning.routes(router, directory, actor)
    return router
