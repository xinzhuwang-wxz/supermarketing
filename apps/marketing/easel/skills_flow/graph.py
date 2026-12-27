"""Bound the graph and reduce each well-formed loop to one DAG vertex."""

from collections import defaultdict
from graphlib import TopologicalSorter, CycleError
from hashlib import sha256
import json
import math
import re

from fastapi import HTTPException

IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]{1,80}")
SENSITIVE = re.compile(
    r"(?i)(?:password|passwd|authorization|cookie|secret|api[-_]?key|access[-_]?key|token|credential|private[-_]?key|密码|密钥|令牌)"
)
SECRET_VALUE = re.compile(
    r"(?i)(?:\bBearer\s+[\w.\-+/=]+|\bsk-[a-z0-9_-]{16,}|://[^/\s]+:[^/\s]+@|(?:token|secret|password|api[_-]?key)\s*[:=]\s*[^\s&]+|-----BEGIN [\w ]*PRIVATE KEY)"
)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def require(condition, message, status=422):
    if not condition:
        raise HTTPException(status, message)


def check_json(value, depth=0):
    require(depth <= 24, "内容嵌套过深")
    if isinstance(value, dict):
        for key, v in value.items():
            require(
                isinstance(key, str)
                and not SENSITIVE.search(key)
                and key not in ("__proto__", "prototype", "constructor"),
                "请移除凭据字段或保留字段",
            )
            check_json(v, depth + 1)
    elif isinstance(value, list):
        for v in value:
            check_json(v, depth + 1)
    elif isinstance(value, str):
        require(not SECRET_VALUE.search(value) and "\x00" not in value, "请移除敏感值或无效文本")
    else:
        require(
            value is None or isinstance(value, (int, float)) and abs(value) <= 2**53 and math.isfinite(value),
            "数值超出安全范围",
        )


def bounded(value, limit=524288):
    check_json(value)
    try:
        require(len(encode(value).encode()) <= limit, "数据过大，请拆分后再试", 413)
    except UnicodeError:
        raise HTTPException(422, "文本编码无效") from None


def ident(value):
    return (
        isinstance(value, str)
        and IDENTIFIER.fullmatch(value)
        and value not in ("input", "__proto__", "constructor", "prototype")
    )


def positive(value, limit):
    return type(value) is int and 0 < value <= limit


def shape(graph):
    require(
        isinstance(graph, dict)
        and not graph.keys() - {"nodes", "edges", "datasets", "maxSteps", "timeoutSeconds"},
        "请检查图字段",
    )
    for k, limit in (("nodes", 128), ("edges", 512), ("datasets", 16)):
        data = graph.get(k, [] if k == "datasets" else None)
        require(isinstance(data, list) and len(data) <= limit, f"{k} 格式不正确或数量超限")
    require(all(ident(k) for k in graph.get("datasets", [])), "数据集标识无效")
    require(
        positive(graph.get("maxSteps", 256), 1024) and positive(graph.get("timeoutSeconds", 60), 1800),
        "执行预算须为 1–1024 步，1–1800 秒",
    )
    for n in graph["nodes"]:
        require(
            isinstance(n, dict)
            and not n.keys() - {"id", "kind", "config", "mapping", "position", "label"}
            and ident(n.get("id"))
            and isinstance(n.get("kind"), str)
            and len(n["kind"]) <= 100
            and isinstance(n.get("config", {}), dict)
            and isinstance(n.get("mapping", {}), dict)
            and isinstance(n.get("label", ""), str),
            "节点标识或配置格式无效",
        )
        position = n.get("position", {"x": 0, "y": 0})
        require(
            isinstance(position, dict)
            and set(position) == {"x", "y"}
            and all(type(v) in (int, float) and abs(v) <= 1e7 for v in position.values()),
            "节点坐标无效",
        )
    for edge in graph["edges"]:
        require(
            isinstance(edge, dict)
            and not edge.keys() - {"id", "source", "target", "port"}
            and isinstance(edge.get("id"), str)
            and ident(edge.get("source"))
            and ident(edge.get("target"))
            and edge.get("port", "") in ("", "true", "false", "body", "exit"),
            "连线格式无效",
        )
    for group in ("nodes", "edges"):
        ids = [item["id"] for item in graph[group]]
        require(len(ids) == len(set(ids)), "节点或连线编号重复")


class Invalid(ValueError):
    def __init__(self, node, message):
        super().__init__(message)
        self.node = node


def ensure(ok, node, message):
    if not ok:
        raise Invalid(node, message)


class Plan:
    def __init__(self, graph):
        shape(graph)
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.inbound = defaultdict(list)
        self.outbound = defaultdict(list)
        links = set()
        for edge in graph["edges"]:
            src, dst, port = edge["source"], edge["target"], edge.get("port", "")
            ensure(src in self.nodes and dst in self.nodes and src != dst, src, "请连接两个不同的现有节点")
            ensure((src, dst, port) not in links, src, "重复连线")
            links.add((src, dst, port))
            self.inbound[dst].append((src, port))
            self.outbound[src].append((dst, port))
        starts = [i for i, n in self.nodes.items() if n["kind"] == "trigger"]
        ensure(len(starts) == 1, "", "请设置唯一的开始节点")
        self.start = starts[0]
        ensure(not self.inbound[self.start], self.start, "开始节点不能有入边")
        self.loops = {}
        contained = set()
        for i, n in self.nodes.items():
            edges = self.outbound[i]
            ports = sorted(p for _, p in edges)
            if n["kind"] == "loop":
                ensure(ports == ["body", "exit"], i, "循环须分别连接循环体与出口")
                body, exit_node = [next(t for t, p in edges if p == port) for port in ("body", "exit")]
                members = self.reachable(body, stop=i)
                ensure(
                    exit_node not in members and not contained.intersection(members),
                    i,
                    "循环体不能重叠或绕过出口",
                )
                for member in members:
                    ensure(
                        self.nodes[member]["kind"] != "loop"
                        and self.outbound[member]
                        and all(s in members or s == i for s, _ in self.inbound[member]),
                        member,
                        "循环体须独立且各路径须回到循环节点，嵌套循环请使用子流程",
                    )
                ensure(any(s in members for s, _ in self.inbound[i]), i, "缺少循环回边")
                self.loops[i] = members
                contained.update(members)
            elif n["kind"] == "condition":
                ensure(ports == ["false", "true"], i, "条件须分别连接 true 和 false 分支")
            else:
                ensure(not any(ports), i, "普通节点不能指定分支出口")
        main = self.nodes.keys() - contained
        self.groups = {"": main, **self.loops}
        reachable = self.reachable(self.start)
        for i in self.nodes:
            ensure(i in reachable, i, "节点与开始节点不连通")
        self.layers = {}
        ancestors = {}
        for scope, group in self.groups.items():
            deps = {i: {s for s, _ in self.inbound[i] if s in group} for i in self.nodes if i in group}
            sorter = TopologicalSorter(deps)
            try:
                sorter.prepare()
            except CycleError as exc:
                raise Invalid(exc.args[1][0], "环路必须通过有界循环节点") from None
            self.layers[scope] = []
            while sorter.is_active():
                layer = sorter.get_ready()
                self.layers[scope].append(layer)
                for i in layer:
                    upstream = set(deps[i])
                    if scope:
                        upstream.add(scope)
                    ancestors[i] = upstream.union(*(ancestors[j] for j in upstream))
                    for field, path in self.nodes[i].get("mapping", {}).items():
                        parts = path.split(".") if isinstance(path, str) else []
                        ensure(
                            field and len(parts) == 2 and parts[1] and parts[0] in ancestors[i] | {"input"},
                            i,
                            "映射应为 input.字段 或 上游节点编号.字段",
                        )
                sorter.done(*layer)

    def reachable(self, start, stop=None):
        seen = set()
        pending = [start]
        while pending:
            i = pending.pop()
            if i != stop and i not in seen:
                seen.add(i)
                pending.extend(t for t, _ in self.outbound[i])
        return seen
