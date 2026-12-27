"""Rehearse a saved edit with the original sample, never carrying over a decision."""

from .graph import Plan, digest, ident, require


def prepare(previous, run, node_id):
    require(
        previous["trial"]
        and previous["source"] == "ui"
        and previous["flowId"] == run["flowId"],
        "请选择本流程的试运行记录",
        403,
    )
    require(
        previous["bindingGeneration"] == run["bindingGeneration"],
        "账号绑定已变化，请重新试运行",
        403,
    )
    require(
        previous["status"] in ("waiting", "failed", "completed"),
        "请先查回原试运行结果",
        409,
    )
    old, new = previous["snapshot"], run["snapshot"]
    plan, prior = Plan(new["graph"]), Plan(old["graph"])
    require(
        ident(node_id) and node_id in plan.nodes and node_id in prior.nodes,
        "请选择草稿和原试运行中都存在的节点",
    )
    run["inputs"] = previous["inputs"]
    run["inputDigest"] = previous["inputDigest"]
    invalid = {node_id}
    same_policy = digest(previous.get("policies", {}).get(old["digest"])) == digest(
        run["policies"].get(new["digest"])
    )
    for i, pin in new["nodes"].items():
        # Only deterministic local transforms. Never cache a permission, external read,
        # manual decision, child frame, loop iteration or simulated write.
        if (
            pin["kind"] not in {"trigger", "copy.text", "condition", "merge"}
            or pin["permissions"]
            or pin["effect"] != "read"
            or not same_policy
            or digest(pin) != digest(old["nodes"].get(i))
            or plan.inbound[i] != prior.inbound[i]
            or plan.nodes[i].get("mapping", {}) != prior.nodes[i].get("mapping", {})
        ):
            invalid.add(i)
    affected = set().union(*(plan.reachable(i) for i in invalid))
    run["rehearsal"] = {
        "runId": previous["id"],
        "nodeId": node_id,
        "reusable": sorted(plan.nodes.keys() - affected),
    }
