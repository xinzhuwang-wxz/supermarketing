"""Receipt metadata over immutable signal revisions, for every producer connection."""

import json
from hashlib import sha256

from fastapi import HTTPException

SCHEMA = """
CREATE TABLE IF NOT EXISTS signal_arrival(
 seq INTEGER PRIMARY KEY,signal TEXT NOT NULL,ordinal INTEGER NOT NULL,
 received TEXT NOT NULL,kind TEXT NOT NULL,prior INTEGER,attempt_digest TEXT,
 FOREIGN KEY(signal,ordinal) REFERENCES revision(signal,ordinal));
CREATE INDEX IF NOT EXISTS signal_arrival_revision ON signal_arrival(signal,ordinal,seq);
CREATE TABLE IF NOT EXISTS signal_attribution(
 signal TEXT PRIMARY KEY REFERENCES signal,ordinal INTEGER NOT NULL,campaign TEXT,work TEXT,
 recorded TEXT NOT NULL,FOREIGN KEY(signal,ordinal) REFERENCES revision(signal,ordinal));
CREATE TRIGGER IF NOT EXISTS record_signal_arrival AFTER INSERT ON revision BEGIN
 INSERT INTO signal_arrival(signal,ordinal,received,kind,prior)
 SELECT NEW.signal,NEW.ordinal,NEW.received,CASE WHEN MAX(ordinal)>NEW.ordinal THEN 'late' ELSE 'received' END,MAX(ordinal)
 FROM revision WHERE signal=NEW.signal AND ordinal<>NEW.ordinal;
 INSERT OR IGNORE INTO signal_attribution
 SELECT id,NEW.ordinal,campaign,work,NEW.received FROM signal WHERE id=NEW.signal AND campaign IS NOT NULL;
END;
CREATE TRIGGER IF NOT EXISTS record_signal_attribution AFTER UPDATE OF campaign,work ON signal
 WHEN NEW.campaign IS NOT NULL AND OLD.campaign IS NULL BEGIN
 INSERT OR IGNORE INTO signal_attribution
 SELECT NEW.id,ordinal,NEW.campaign,NEW.work,strftime('%Y-%m-%dT%H:%M:%fZ','now')
 FROM revision WHERE signal=NEW.id ORDER BY ordinal DESC LIMIT 1;
END;
CREATE TRIGGER IF NOT EXISTS record_reference_replay AFTER INSERT ON source_reference BEGIN
 INSERT INTO signal_arrival(signal,ordinal,received,kind,prior)
 SELECT signal,ordinal,NEW.checked,'duplicate',ordinal FROM revision
 WHERE signal=NEW.signal AND received<>NEW.checked AND ordinal=(SELECT MAX(ordinal) FROM revision WHERE signal=NEW.signal);
END;
"""


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def replay(db, sid, ordinal, stamp, conflict=None):
    db.execute(
        """INSERT INTO signal_arrival(signal,ordinal,received,kind,attempt_digest)
                VALUES(?,?,?,?,?)""",
        (
            sid,
            ordinal,
            stamp,
            "conflict" if conflict else "duplicate",
            digest(conflict) if conflict else None,
        ),
    )


def envelope(db, signal, revision, scope, payload):
    """Read normalized fields but retain the digest of the immutable input bytes."""
    sid, ordinal = signal["id"], revision["ordinal"]
    arrivals = [
        dict(row)
        for row in db.execute(
            """SELECT seq,received,kind,prior,attempt_digest
                 FROM signal_arrival WHERE signal=? AND ordinal=? ORDER BY seq""",
            (sid, ordinal),
        )
    ]
    if not arrivals or arrivals[0]["kind"] not in ("received", "late"):
        arrivals.insert(
            0, dict(received=revision["received"], kind="historical", prior=None)
        )
    attribution = db.execute(
        "SELECT * FROM signal_attribution WHERE signal=?", (sid,)
    ).fetchone()
    owner = db.execute(
        "SELECT account,generation FROM signal_owner WHERE signal=?", (sid,)
    ).fetchone()
    campaign = signal["campaign"]
    work = signal["work"] or payload.get("sourceWork")
    prior = arrivals[0]["prior"]
    cause = payload.get("causation") or (
        f"{sid}:{prior}" if prior and prior < ordinal else None
    )
    if not cause and signal["key"].startswith(("community:", "feedback-question:")):
        cause = signal["key"]
    if not cause and signal["source"] == "batch":
        cause = "batch:" + signal["key"]
    if not cause and payload.get("publicationId"):
        cause = "publication:" + payload["publicationId"]
    return dict(
        id=f"{sid}:{ordinal}",
        schemaVersion=1,
        producer=payload.get("producer") or signal["source"],
        sourceEventId=signal["key"],
        identityMethod=payload.get("identityMethod", "source-key"),
        revision=ordinal,
        received=revision["received"],
        eventTime=payload.get("observed"),
        origin=payload.get("referenceType") or signal["source"],
        payloadRef=f"revision/{sid}/{ordinal}",
        digest=digest(revision["payload"]),
        batch=signal["key"] if signal["source"] == "batch" else None,
        campaign=campaign,
        work=work,
        correlationId=campaign or payload.get("publicationId") or sid,
        causationId=cause,
        scope=scope,
        owner=dict(owner) if owner else None,
        attribution=dict(attribution) if attribution else None,
        simulation=bool(
            payload.get("simulation")
            or str(payload.get("sourceDescription", "")).startswith(
                ("simulation · ", "演练 · ")
            )
        ),
        coalesced=[
            dict(r)
            for r in db.execute(
                "SELECT producer,delivery,revision FROM signal_coalesced WHERE signal=? AND ordinal=?",
                (sid, ordinal),
            )
        ]
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='signal_coalesced'"
        ).fetchone()
        else [],
        arrivals=arrivals,
    )


def verify_work_target(db, work, campaign, viewer):
    if (
        not work
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='allocation_work'"
        ).fetchone()
    ):
        return
    assigned = db.execute(
        """SELECT a.account,r.campaign FROM allocation_work a
            JOIN work_ref r ON a.id=r.id WHERE a.id=?""",
        (work,),
    ).fetchone()
    if assigned and (assigned["account"] != viewer or assigned["campaign"] != campaign):
        raise HTTPException(404, "请在原工作所属账号确认后续输入")


def validate_cause(db, cause, campaign, work, viewer, private, owners):
    if not cause:
        return None
    sid, sep, version = cause.rpartition(":")
    if (
        not sep
        or not version.isascii()
        or not version.isdigit()
        or not 0 < int(version) < 2**53
    ):
        raise HTTPException(422, "请使用原事件编号与修订号")
    row = db.execute(
        """SELECT s.*,r.ordinal FROM signal s JOIN revision r ON r.signal=s.id
        WHERE s.id=? AND r.ordinal=?""",
        (sid, int(version)),
    ).fetchone()
    if (
        not row
        or not campaign
        or row["campaign"] != campaign
        or campaign in private
        or row["work"]
        and row["work"] != work
        or owners.get(sid, viewer) != viewer
        or row["source"] == "batch"
        or row["key"].startswith("feedback-question:")
    ):
        raise HTTPException(409, "前序事件与当前工作或可见范围不一致")
    return f"{sid}:{row['ordinal']}"


def evidence_key(body, campaign, work, version, viewer):
    # Explicitly caused requests are deduplicated across producer delivery IDs,
    # but never across owners, observation times, purposes or brief changes.
    projection = {
        k: body.get(k)
        for k in (
            "source",
            "evidence",
            "sourceDescription",
            "purpose",
            "gap",
            "counterexample",
            "observed",
        )
    }
    return digest(
        json.dumps(
            [projection, campaign, work, version, viewer],
            sort_keys=True,
            ensure_ascii=False,
        )
    )


def prior_trigger(db, body, campaign, work, viewer):
    db.execute("""CREATE TABLE IF NOT EXISTS signal_trigger(
                 fingerprint TEXT PRIMARY KEY, signal TEXT,ordinal INTEGER,rule TEXT,
                 FOREIGN KEY(signal,ordinal) REFERENCES revision(signal,ordinal))""")
    version = db.execute(
        "SELECT brief_version FROM campaign WHERE id=?", (campaign,)
    ).fetchone()[0]
    key = evidence_key(body, campaign, work, version, viewer)
    row = db.execute(
        "SELECT signal,ordinal FROM signal_trigger WHERE fingerprint=?", (key,)
    ).fetchone()
    return key, row


def alias(db, body, viewer, campaign, work, original=None):
    """Pin the producer's own delivery ID even when the downstream intent coalesces."""
    scope = digest(json.dumps(viewer))
    key = (body["source"], body["key"], body["revision"], scope)
    signature = digest(json.dumps([body, campaign, work], sort_keys=True))
    db.execute("""CREATE TABLE IF NOT EXISTS signal_coalesced(
       producer TEXT,delivery TEXT,revision INTEGER,scope TEXT,signature TEXT,signal TEXT,ordinal INTEGER,
       PRIMARY KEY(producer,delivery,revision,scope),
       FOREIGN KEY(signal,ordinal) REFERENCES revision(signal,ordinal))""")
    if original:
        db.execute(
            "INSERT INTO signal_coalesced VALUES(?,?,?,?,?,?,?)",
            (*key, signature, *original),
        )
    return db.execute(
        """SELECT signal,ordinal,signature=? AS identical FROM signal_coalesced
                 WHERE producer=? AND delivery=? AND revision=? AND scope=?""",
        (signature, *key),
    ).fetchone()
