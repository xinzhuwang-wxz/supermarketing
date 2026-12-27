"""Current open diagnostic records, grouped without rereading any ledger."""

from collections import defaultdict


def resource(row):
    if row["kind"] == "work":
        # One ready plan can need both resources. Never multiply its denominator.
        return "+".join(row["resources"]) or "work"
    return row["kind"]


def pressure(rows):
    """Annotate validated, priority-ordered rows. Queue ages are open waits, not latency."""
    buckets = defaultdict(list)
    for index, row in enumerate(rows):
        row["human"] = row["status"] in {"handoff", "needs_image"} or row.get("human", False)
        row["actionRequired"] = (row["status"] not in {"running", "queued", "claimed", "dispatching"}
                                 or row["kind"] == "work" and row["status"] == "queued")
        row["bucket"] = f'{row["mode"]}:{row["kind"]}:{resource(row)}'
        buckets[row["bucket"]].append(index)

    # Keep urgent checks ahead of deadline warnings, then direct work before observation.
    def order(index):
        row = rows[index]
        return (0 if row["priority"] <= 1 else 1 if row["actionRequired"] else 2, index)

    groups = []
    for key, indices in buckets.items():
        group = [rows[i] for i in indices]
        queued = [r for r in group if r["status"] == "queued"]
        waits = sorted(r["waitSeconds"] for r in queued if "waitSeconds" in r)
        deadlines = [r["deadline"] for r in group if "deadline" in r]
        first = min(indices, key=order)
        groups.append({
            "key": key, "mode": group[0]["mode"], "resource": resource(group[0]),
            "first": first, "total": len(group),
            "actions": sum(r["actionRequired"] for r in group),
            "human": sum(r["human"] for r in group),
            "failed": sum(r["status"] == "failed" for r in group),
            "queued": len(queued), "timed": len(waits),
            "p50": waits[(len(waits) - 1) // 2] if waits else None,
            "p95": waits[(95 * len(waits) - 1) // 100] if waits else None,
            "longest": waits[-1] if waits else None,
            "deadlines": len(deadlines), "earliest": min(deadlines, default=None),
            "soon": sum(r.get("risk") == "soon" for r in group),
            "overdue": sum(r.get("risk") == "overdue" for r in group),
        })
    return sorted(groups, key=lambda g: order(g["first"]))
