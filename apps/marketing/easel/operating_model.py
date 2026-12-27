"""Business identity and visibility contracts shared by operator, Agent and workflow views.

References point to domain-owned records. They carry no authority to write, approve,
run, restore or publish. Re-resolve the owning record for every such action.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
import json
from types import MappingProxyType


class Domain(str, Enum):
    OPERATIONS = "operations"
    KNOWLEDGE = "knowledge"
    DECISION = "decision"
    EXECUTION = "execution"
    IMPROVEMENT = "improvement"


@dataclass(frozen=True, slots=True)
class RecordKind:
    owner: Domain
    discusses: bool = False


# The workspace only exposes kinds with a registered scoped projector. A new provider
# must declare its owner and explicitly opt into read-only discussion.
RECORDS = MappingProxyType({
    "calendar": RecordKind(Domain.OPERATIONS),
    "radar": RecordKind(Domain.KNOWLEDGE),
    "media": RecordKind(Domain.KNOWLEDGE),
    "capture": RecordKind(Domain.KNOWLEDGE, True),
    "signal": RecordKind(Domain.DECISION, True),
    "decision": RecordKind(Domain.DECISION, True),
    "allocation": RecordKind(Domain.DECISION, True),
    "flow": RecordKind(Domain.EXECUTION, True),
    "schedule": RecordKind(Domain.EXECUTION, True),
    "run": RecordKind(Domain.EXECUTION, True),
    "manuscript": RecordKind(Domain.EXECUTION, True),
    "art": RecordKind(Domain.EXECUTION, True),
    "version": RecordKind(Domain.EXECUTION, True),
    "creative": RecordKind(Domain.EXECUTION, True),
    "delivery": RecordKind(Domain.EXECUTION, True),
    "publication": RecordKind(Domain.EXECUTION),
    "feedback": RecordKind(Domain.IMPROVEMENT, True),
})


def digest(value):
    snapshot = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(snapshot.encode()).hexdigest()


def task_key(item):
    return item["kind"] + ":" + item["id"]


class ScopeChanged(ValueError):
    """The selected authority, its generation or the business revision moved."""


@dataclass(frozen=True, slots=True)
class Scope:
    account: str
    generation: int | None

    def __post_init__(self):
        if self.account:
            if type(self.generation) is not int or self.generation < 0:
                raise ScopeChanged("请选择有效的账号与绑定代次")
        elif self.generation is not None:
            raise ScopeChanged("未分配的工作区没有账号绑定代次")

    def current(self, row):
        recorded = row.get("generation")
        return recorded is None or (type(recorded) is int and recorded == self.generation)

    def can_discuss(self, row):
        descriptor = RECORDS.get(row["kind"])
        if not descriptor or not descriptor.discusses or not self.current(row):
            return False
        return row["kind"] != "schedule" or row.get("generation") is not None

    def resolve(self, view, kind, identity, *, revision, marker="", expected=None):
        if view["accountId"] != self.account:
            raise ScopeChanged("账号已变化，请切回原账号")
        if kind not in RECORDS or kind in view["unavailable"]:
            raise LookupError("当前范围无法核对原任务")
        matches = [item for item in view["items"] if item["kind"] == kind and item["id"] == identity]
        if len(matches) != 1:
            raise LookupError("当前范围无法唯一定位原任务")
        row = matches[0]
        if (not self.current(row) or row["revision"] != revision
                or (marker and digest(row) != marker)
                or any(row.get(key) != value for key, value in (expected or {}).items())):
            raise ScopeChanged("任务状态、版本或授权代次已变化，请返回原记录核对")
        return row


def _relation(source, target):
    """Find a direct business relationship. Labels and page URLs never establish ownership."""
    left, right = source["context"], target["context"]
    if source["kind"] == "manuscript":
        if target["kind"] == "art" and source["reference"] == target["reference"] and source["target"] == target["target"]:
            return "artwork"
        if target["kind"] == "calendar" and left.get("日历") == target["id"]:
            return "planned"
    if source["kind"] in ("schedule", "flow"):
        if target["kind"] == "manuscript" and any(
            output["id"] == target["id"] and output["target"] == target["target"]
            for output in source.get("outputs", ())
        ):
            return "created"
        if (source["kind"] == "schedule" and target["kind"] == "flow"
                and source.get("operationId") == target["id"] and source["reference"] == target["reference"]):
            return "launched"
    if source["kind"] == "version":
        if target["kind"] == "run" and left.get("制作运行") == target["id"]:
            return "adopted"
        if target["kind"] in ("feedback", "delivery", "creative") and right.get("作品版本") == source["id"]:
            return "version"
    if source["kind"] == "delivery" and target["kind"] == "feedback" and right.get("交付") == source["id"]:
        return "observed"
    if source["kind"] == "signal" and left.get("活动") and left.get("活动") == right.get("活动"):
        if right.get("信号") == source["id"]:
            return "allocated"
    return ""


def connections(scope, snapshot, item):
    """Only join already authorized rows. Direct relations precede work-level context."""
    exact, nearby = [], []
    work = item["context"].get("工作")
    for other in snapshot["items"]:
        if (other is item or other["kind"] in snapshot["unavailable"] or not scope.current(other)
                or task_key(other) == task_key(item)):
            continue
        reason = _relation(item, other) or _relation(other, item)
        if reason:
            exact.append((reason, other))
        elif work and "、" not in work and work == other["context"].get("工作"):
            nearby.append(("work", other))
    return exact + nearby
