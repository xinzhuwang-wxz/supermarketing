"""Versioned originals and independently reviewed social drafts in one outputs directory."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from easel.file_lock import FileLock
from easel.harnesses.store import write_json


class Conflict(ValueError):
    """A stale edit or competing source cannot replace a saved revision."""


class Missing(LookupError):
    """No matching original or variant exists."""


def _fingerprint(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_current(item: dict) -> None:
    if item.get("latestId", item["id"]) != item["id"]:
        raise Conflict("历史稿件保留原始记录，请打开最新版本")


def variant_by_id(item: dict, variant_id: str, revision: int) -> dict:
    """Require an exact revision before mutating any variant."""
    from easel.manuscript_edits import has_open_conflict

    _require_current(item)
    variant = next((v for v in item["variants"] if v["id"] == variant_id), None)
    if not variant:
        raise Missing("平台稿件不存在")
    if type(revision) is not int or variant["revision"] != revision:
        raise Conflict("此版本已被其他窗口或 Agent 更新，请刷新后再编辑")
    if variant["status"] == "published":
        raise Conflict("已发布版本保留原始记录，请另存新版本")
    if has_open_conflict(item, variant_id):
        raise Conflict("当前稿件有待处理的协作冲突，请先处理差异")
    return variant


def save_variant(item: dict, fields: dict) -> dict:
    """Deduplicate retries and invalidate only the edited version's approval."""
    from easel.manuscript_edits import record_revision, require_legacy_edit_allowed

    _require_current(item)
    fields = fields.copy()
    variant_id = fields.pop("id", None)
    revision = fields.pop("revision", None)
    if bool(variant_id) != (revision is not None):
        raise Conflict("修改平台稿件需要同时提供编号和版本号")
    if variant_id:
        variant = variant_by_id(item, variant_id, revision)
        if all(variant.get(k) == value for k, value in fields.items()):
            return variant
        require_legacy_edit_allowed(item, variant, fields)
        record_revision(item, variant)
    else:
        for existing in item["variants"]:
            if existing["status"] != "published" and all(existing.get(k) == v for k, v in fields.items()):
                return existing
        variant = {"id": uuid.uuid4().hex, "revision": 0, "createdAt": _now()}
        item["variants"].append(variant)
    variant.update(
        fields,
        status="draft",
        date="",
        time="",
        url="",
        scheduleId="",
        scheduleRevision="",
        packagePath="",
        reviewedAt="",
        receiptId="",
        receiptSource="",
        revision=variant["revision"] + 1,
        updatedAt=_now(),
    )
    record_revision(item, variant)
    return variant


def _history_media(history: dict) -> Iterator[dict]:
    """Fail closed if a lost snapshot or candidate could conceal a reference."""
    message = "修订历史的素材引用不完整，请先恢复稿件快照和冲突记录，再清理素材"
    if not isinstance(history, dict) or not all(
        isinstance(history.get(key), dict) for key in ("snapshots", "conflicts")
    ):
        raise Conflict(message)
    for snapshot in history["snapshots"].values():
        if not isinstance(snapshot, dict) or "media" not in snapshot:
            raise Conflict(message)
        yield snapshot
    for row in history["conflicts"].values():
        if not isinstance(row, dict):
            raise Conflict(message)
        copies = [row.get(key) for key in ("base", "current", "incoming")]
        if not all(isinstance(copy, dict) for copy in copies):
            raise Conflict(message)
        # Older text-only conflicts have no media fields on any of the three copies.
        if any("media" in copy or "mediaHashes" in copy for copy in copies):
            if any("media" not in copy for copy in copies):
                raise Conflict(message)
        elif not all(isinstance(copy.get(k), str) for copy in copies for k in ("title", "body")):
            raise Conflict(message)
        yield from copies


class Manuscripts:
    """One atomically replaced JSON record per source version, with OS-owned write locks."""

    def __init__(self, outputs: Path, *, reset_variant=None):
        self.reset_variant = reset_variant
        self.root = outputs / "_manuscripts"

    def media_lock(self) -> FileLock:
        """Serialize media adoption with deletion across workbench processes."""
        return FileLock(self.root / ".media-references.lock")

    def media_references(self, schedule: list[dict]) -> dict[Path, str]:
        """Read all current media owners once while the caller holds the media lock."""
        outputs = self.root.parent.resolve()
        owners: dict[Path, str] = {}

        def collect(entry, owner):
            paths = entry.get("media", [])
            if not isinstance(paths, list) or any(not isinstance(path, str) or not path.strip() for path in paths):
                raise Conflict("稿件的素材清单无法读取，请先恢复素材引用，再清理素材")
            for relative in [*paths, entry.get("packagePath")]:
                if relative:
                    owners.setdefault((outputs / relative).resolve(), owner)

        for item in self.list():
            snapshots = []
            for history in item.get("variantEdits", {}).values():
                snapshots.extend(_history_media(history))
            for entry in [item, *item["variants"], *snapshots]:
                collect(entry, entry.get("title") or item.get("title") or "未命名稿件")
        for row in schedule:
            if row.get("manualDraft"):
                collect(row["manualDraft"], row.get("title") or "人工草稿")
        return owners

    def media_owner(self, target: Path, schedule: list[dict]) -> str | None:
        """Find a manuscript or calendar draft using this file or a descendant."""
        for path, owner in self.media_references(schedule).items():
            if path.is_relative_to(target):
                return owner
        return None

    def _path(self, key: str) -> Path:
        if not re.fullmatch("[0-9a-f]{32}", key):
            raise Missing("原稿不存在")
        return self.root / f"{key}.json"

    def get(self, key: str) -> dict:
        try:
            item = json.loads(self._path(key).read_text(encoding="utf-8"))
            if (
                not isinstance(item, dict)
                or item.get("id") != key
                or not isinstance(item.get("variants"), list)
            ):
                raise ValueError
            return item
        except FileNotFoundError:
            raise Missing("原稿不存在") from None
        except ValueError:
            raise OSError("稿件记录损坏") from None

    def list(self, *, project=None) -> list[dict]:
        """A projection preserves the source/version keys used to determine the latest original."""
        records = (self.get(path.stem) for path in self.root.glob("*.json"))
        items = sorted(
            map(project, records) if project else records,
            key=lambda item: (item["createdAt"], item["id"]),
            reverse=True,
        )
        latest = {}
        for item in items:
            source = (item["source"], item["sourceId"])
            item["latestId"] = latest.setdefault(source, item["id"])
        return items

    def _source_lock(self, source: str, identifier: str) -> FileLock:
        return FileLock(self.root / f".source-{_fingerprint([source, identifier])}.lock")

    def _latest_id(self, item: dict) -> str:
        # The existing, immutable source records remain authoritative after restore.
        latest = item
        for path in self.root.glob("*.json"):
            if path.stem != item["id"]:
                other = self.get(path.stem)
                if (other["source"], other["sourceId"]) == (item["source"], item["sourceId"]):
                    latest = max(latest, other, key=lambda row: (row["createdAt"], row["id"]))
        return latest["id"]

    def require_latest(self, item: dict) -> None:
        """Check an already loaded read model before using it outside an edit."""
        if self._latest_id(item) != item["id"]:
            raise Conflict("历史稿件保留原始记录，请打开最新版本")

    def create(self, original: dict, *, initial_variant: dict | None = None,
               creation_receipt: dict | None = None) -> dict:
        """Keep source versions immutable even when a new external revision arrives."""
        digest = _fingerprint([original[k] for k in ("title", "body", "media", "mediaHashes")])
        source_id = original["sourceId"] or digest
        source_version = original["sourceVersion"] or digest
        key = _fingerprint([original["source"], source_id, source_version])[:32]
        path = self._path(key)
        receipt = None if creation_receipt is None else {
            **deepcopy(creation_receipt), "initialVariantFingerprint": _fingerprint(initial_variant),
            "originalFingerprint": _fingerprint(original),
        }
        if initial_variant is not None and any(initial_variant.get(k) is not None for k in ("id", "revision")):
            raise Conflict("首个平台稿件必须使用新版本")
        if initial_variant is not None and receipt is None:
            raise Conflict("初始化平台稿件需要创建操作回执")
        request_id = receipt.get("requestId") if receipt is not None else None
        if receipt is not None and (
            not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128
        ):
            raise Conflict("请提供有效的创建操作编号")
        request_lock = FileLock(self.root / f".create-{_fingerprint(request_id)}.lock") if receipt else nullcontext()
        with request_lock, FileLock(path.with_suffix(".lock")), self._source_lock(original["source"], source_id):
            if path.exists():
                item = self.get(key)
                if any(item.get(k, []) != original[k] for k in ("title", "body", "media", "mediaHashes")):
                    raise Conflict("同一来源版本的正文或素材已变化，请提供新的来源版本号")
                if receipt is not None and item.get("creationReceipt") != receipt:
                    raise Conflict("创建操作编号、归属或首稿内容已变化")
                return item
            if receipt is not None:
                for other in self.root.glob("*.json"):
                    if self.get(other.stem).get("creationReceipt", {}).get("requestId") == request_id:
                        raise Conflict("创建操作编号已被其他原稿使用")
            now = _now()
            item = dict(
                original,
                id=key,
                sourceId=source_id,
                sourceVersion=source_version,
                createdAt=now,
                updatedAt=now,
                variants=[],
            )
            if receipt is not None:
                item["creationReceipt"] = receipt
            if initial_variant is not None:
                variant = save_variant(item, initial_variant)
                if variant.get("generationContract"):
                    from .manuscript_assessment import reset
                    (self.reset_variant or reset)(item, variant, self.root.parent)
            write_json(path, item)
            return item

    @contextmanager
    def edit(self, key: str) -> Iterator[dict]:
        from easel.manuscript_edits import record_revision

        path = self._path(key)
        with FileLock(path.with_suffix(".lock")):
            item = self.get(key)
            with self._source_lock(item["source"], item["sourceId"]):
                before = deepcopy(item)
                item["latestId"] = self._latest_id(item)
                yield item
                item.pop("latestId")
                if item == before:
                    return
                prior = {v["id"]: v for v in before["variants"] if "id" in v}
                for variant in item["variants"]:
                    previous = prior.get(variant.get("id"))
                    if previous is None or previous.get("revision") != variant.get("revision"):
                        if previous is not None:
                            record_revision(item, previous)
                        record_revision(item, variant)
                item["updatedAt"] = _now()
                write_json(path, item)
