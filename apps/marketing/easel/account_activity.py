"""Small, owner-only projections for the account directory and matrix."""

from .read_ledger import ledger


def recent_work(root, account, work=None):
    with ledger(root / "signals.sqlite3", "allocation_work") as db:
        if db is None:
            return []
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        items = []
        for row in db.execute("""
            SELECT w.id AS work,w.state,r.campaign,r.title,w.opportunity
            FROM allocation_work w JOIN work_ref r ON w.id=r.id
            WHERE w.account=? AND (? IS NULL OR w.id=?)
            ORDER BY w.rowid DESC LIMIT 5
        """, (account, work, work)):
            item = dict(row)
            items.append(item)
            target = (row["work"], account)
            if "creative_version" in tables:
                head = db.execute("""
                    SELECT id AS version,number,run,json_extract(body,'$.title') AS title
                    FROM creative_version WHERE work=? AND account=? ORDER BY number DESC LIMIT 1
                """, target).fetchone()
                if head:
                    item.update(head)
                if "allocation_output" in tables:
                    adopted = db.execute("""
                        SELECT v.id AS version,v.number,v.run,o.key AS operation
                        FROM allocation_output o JOIN creative_version v ON v.id=o.evidence AND v.work=o.work
                        WHERE o.work=? AND v.account=? AND o.status='adopted' ORDER BY o.rowid DESC LIMIT 1
                    """, target).fetchone()
                    if adopted:
                        item["adopted"] = dict(adopted)
                if "manual_delivery" in tables:
                    delivery = db.execute("""
                        SELECT d.id,d.generation,d.version,v.number,json_extract(d.manifest,'$.subjectAtExport') AS subject
                        FROM manual_delivery d JOIN creative_version v
                          ON v.id=d.version AND v.work=d.work AND v.account=d.account
                        WHERE d.work=? AND d.account=? ORDER BY d.rowid DESC LIMIT 1
                    """, target).fetchone()
                    if delivery:
                        item["delivery"] = dict(delivery)
            if "work_run" in tables:
                run = db.execute("""
                    SELECT id AS run,package FROM work_run
                    WHERE work=? AND account=? AND (? IS NULL OR id=?) ORDER BY rowid DESC LIMIT 1
                """, (*target, item.get("run"), item.get("run"))).fetchone()
                if run:
                    item.update(run)
        return items
