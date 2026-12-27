"""Page the local operator's directory independently of the selected account."""
import json
from os.path import commonprefix

from .account_package_profile import public_profile
from .read_ledger import ledger


def search_clause(db, query, labels, viewer):
    terms = query.casefold().split()
    if not terms:
        return ""

    def matches(name, account_id, platform, positioning, brand, group, audience):
        fields = [str(value or "").casefold() for value in
                  (name, account_id, platform, labels.get(platform), positioning, brand, group, audience)]
        return all(any(term in value for value in fields) for term in terms)

    db.create_function("matches_directory", 7, matches)
    # Audience is private. Only the text visible on the selected card may affect counts.
    db.create_function("selected_account_id", 0, lambda: viewer)
    return """ AND matches_directory(name,id,platform,json_extract(body,'$.positioning'),
        json_extract(body,'$.brand'),json_extract(body,'$.group'),
        CASE WHEN id=selected_account_id() THEN substr(json_extract(body,'$.audience'),1,240) END)"""


def page(directory, viewer, labels, *, overview, limit, offset, query, platform, brand, group, binding, exact_name):
    options = {"platform": [], "brand": [], "group": []}
    result = dict(accounts=[], current=None, total=0, count=0, offset=offset)
    if overview:
        result["options"] = options
    with ledger(directory.root / "accounts.sqlite3", "account") as db:
        if db is None:
            return result
        result["count"] = db.execute("SELECT count(*) FROM account").fetchone()[0]
        packages = (overview or query or brand or group) and db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='package_head'").fetchone()
        metadata = "v.body,h.active AS version" if packages else "NULL AS body,NULL AS version"
        join = """LEFT JOIN package_head h ON h.account=a.id AND h.active>0
            LEFT JOIN package_version v ON v.account=h.account AND v.version=h.active""" if packages else ""
        source = f"""WITH directory AS (
            SELECT a.id,a.name,a.platform,a.revision,a.generation,a.grant_id,a.subject,{metadata}
            FROM account a {join}
        ) """
        where = """ WHERE (?='' OR platform=?) AND (?='' OR trim(json_extract(body,'$.brand'))=?)
            AND (?='' OR trim(json_extract(body,'$.group'))=?) AND (?='' OR (grant_id IS NOT NULL)=?)"""
        values = (platform, platform, brand, brand, group, group, binding, int(binding == "bound"))
        if exact_name:
            where += " AND name=?"
            values += (exact_name,)
        where += search_clause(db, query, labels, viewer)

        def card(row):
            item = directory._view(row)
            if row["id"] != viewer:
                item["subject"] = None
            if overview and row["body"]:
                item["overview"] = public_profile(json.loads(row["body"]), row["version"], row["id"] == viewer)
            return item

        if not limit:
            result["total"] = result["count"]
        else:
            total = db.execute(source + "SELECT count(*) FROM directory" + where, values).fetchone()[0]
            result["total"] = total
            if overview:
                choices = {key: set() for key in options}
                for row in db.execute(source + """SELECT DISTINCT platform,trim(json_extract(body,'$.brand')),
                                      trim(json_extract(body,'$.group')) FROM directory"""):
                    for key, value in zip(choices, row):
                        if value:
                            choices[key].add(value)
                result["options"] = {key: sorted(items) for key, items in choices.items()}
            rows = db.execute(source + "SELECT * FROM directory" + where +
                              " ORDER BY platform='wechat-oa' DESC,platform,name COLLATE NOCASE,id LIMIT ? OFFSET ?",
                              (*values, limit, offset))
            result["accounts"] = [card(row) for row in rows]
        if viewer:
            current = db.execute(source + "SELECT * FROM directory WHERE id=?", (viewer,)).fetchone()
            if current:
                result["current"] = card(current)
        for item in [*result["accounts"], result["current"]]:
            if not item:
                continue
            account_id = item["accountId"]
            if db.execute("SELECT 1 FROM account WHERE platform=? AND name=? AND id<>? LIMIT 1",
                          (item["platform"], item["displayName"], account_id)).fetchone():
                item.update(identity_labels(db, account_id))
        return result


def identity_labels(db, account_id):
    # Adjacent IDs in the primary-key index suffice to distinguish same-name
    # entries across pages, without sending the rest of the directory.
    neighbors = db.execute("""SELECT (SELECT max(id) FROM main.account WHERE id<?),
                             (SELECT min(id) FROM main.account WHERE id>?)""",
                           (account_id, account_id)).fetchone()
    size = 1 + max(len(commonprefix([account_id, other or ""])) for other in neighbors)
    return dict(duplicate=True, prefix=account_id[:max(8, size)], compactPrefix=account_id[:max(4, size)][-4:])
