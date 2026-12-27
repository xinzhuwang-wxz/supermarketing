"""Three-way editorial changes on platform variants, under the manuscript write lock.

All operations modify the caller's manuscript record in memory. The Manuscripts
store atomically commits the variant, snapshot history and operation receipt.
"""
from __future__ import annotations

import re
import unicodedata
from copy import deepcopy
from difflib import SequenceMatcher
from typing import NamedTuple

from easel.article_copy import article_text
from easel.manuscripts import Conflict, Missing, _now


_COPY_FIELDS = ("title", "body")
_OWNER_FIELDS = (
    "platform", "accountId", "ownerEpoch", "editorialGeneration", "publishTargetChosen", "publishTargetGeneration", "manualOnly", "creationAccountId",
)
_CONTEXT_FIELDS = (
    "media", "mediaHashes", "placements", "captions", "coverMissing", "tags",
    "format", "mode", "skill", "requestOnly", "summary", "imageEvidence", "visualReview",
)
_SNAPSHOT_FIELDS = (
    "id", "revision", "status", "reviewedAt", "createdAt", "updatedAt",
    *_COPY_FIELDS, *_OWNER_FIELDS, *_CONTEXT_FIELDS,
)


def _variant(item: dict, variant_id: str) -> dict:
    for variant in item["variants"]:
        if variant.get("id") == variant_id:
            return variant
    raise Missing("平台稿件不存在")


def _snapshot(variant: dict) -> dict:
    return deepcopy({key: variant[key] for key in _SNAPSHOT_FIELDS if key in variant})


def _new_history(item: dict, variant: dict) -> dict:
    return {
        "originalId": item["id"], "variantId": variant["id"],
        "snapshots": {}, "operations": {}, "conflicts": {}, "lock": None,
    }


def _history(item: dict, variant: dict) -> dict:
    history = item.setdefault("variantEdits", {}).setdefault(
        variant["id"], _new_history(item, variant)
    )
    if (history["originalId"], history["variantId"]) != (item["id"], variant["id"]):
        raise Conflict("修订历史归属不一致")
    return history


def record_revision(item: dict, variant: dict) -> None:
    """Capture the first observed state of a revision, including legacy writes."""
    if not variant.get("id") or type(variant.get("revision")) is not int:
        return
    history = _history(item, variant)
    key = str(variant["revision"])
    if key in history["snapshots"]:
        return
    history["snapshots"][key] = _snapshot(variant)
    # Keep delivery metadata out of merge inputs and the public editing contract.
    contract = variant.get("generationContract") or {}
    facts = {k: variant[k] for k in ("date", "receiptSource") if variant.get(k)}
    if contract.get("accountId") and contract.get("accountId") == variant.get("accountId"):
        facts["bindingGeneration"] = contract.get("bindingGeneration")
    if facts:
        history.setdefault("versionFacts", {})[key] = facts


def _check_open_history(history: dict) -> None:
    """Do not reconstruct missing conflict evidence from the live draft."""
    message = "协作冲突记录不完整，请先恢复原修订记录，再核对双方改动"
    for key, row in history["conflicts"].items():
        if isinstance(row, dict) and row.get("status") == "resolved":
            continue
        if not isinstance(row, dict) or row.get("status") != "open" or row.get("id") != key:
            raise Conflict(message)
        if not row.get("reason") or any(type(row.get(field)) is not int for field in ("baseRevision", "currentRevision")):
            raise Conflict(message)
        for name in ("base", "current", "incoming"):
            copy = row.get(name)
            if not isinstance(copy, dict) or any(not isinstance(copy.get(k), str) for k in _COPY_FIELDS):
                raise Conflict(message)
        if any("media" in row[name] for name in ("base", "current", "incoming")):
            for name in ("base", "current", "incoming", "proposed"):
                data = row.get(name)
                if not isinstance(data, dict) or not {*_COPY_FIELDS, "summary", *MEDIA_FIELDS}.issubset(data):
                    raise Conflict(message)


def get_edit_history(item: dict, variant_id: str) -> dict:
    variant = _variant(item, variant_id)
    history = deepcopy(item.get("variantEdits", {}).get(variant_id) or _new_history(item, variant))
    history["snapshots"].setdefault(str(variant["revision"]), _snapshot(variant))
    history.pop("versionFacts", None)
    _check_open_history(history)
    for conflict in history["conflicts"].values():
        if conflict["status"] == "open":
            conflict["sourceReviewRequired"] = _requires_source_check(conflict)
    return history


def has_open_conflict(item: dict, variant_id: str) -> bool:
    history = item.get("variantEdits", {}).get(variant_id, {})
    return any(not isinstance(row, dict) or row.get("status") != "resolved"
               for row in history.get("conflicts", {}).values())


def _locked(history: dict) -> bool:
    return bool(history.get("lock") and history["lock"]["locked"])


_NUMBER = re.compile(
    r"([+-]?\d+(?:\.\d+)?)\s*"
    r"(%|个百分点|万元|亿元|美元|元|万人|亿人|人|万|亿|个|家|台|件|次|款|倍|天|小时|分钟|秒|年|月|日|岁|折|公里|公斤|kg|km|GB)?"
)


def _numbers(value: str) -> dict[str, set[str]]:
    # Dates and tracking keys embedded in a source URL aren't editorial facts.
    plain = re.sub(r"https?://\S+", "", unicodedata.normalize("NFKC", value), flags=re.I)
    result: dict[str, set[str]] = {}
    for raw, unit in _NUMBER.findall(plain):
        integer, _, decimal = raw.partition(".")
        normalized = integer.removeprefix("+") + "." + decimal.rstrip("0")
        result.setdefault(unit, set()).add(normalized)
    return result


def _numeric_mismatch(copy: dict, current: dict) -> bool:
    """Flag new disagreements in like units. Human review covers meaning and mixed units."""
    title = _numbers(copy["title"])
    body = _numbers(copy["body"])
    previous_title = _numbers(current["title"])
    previous_body = _numbers(current["body"])
    for unit in title.keys() & body.keys():
        if title[unit] <= body[unit]:
            continue
        if unit == "" and (len(title[unit]) > 1 or len(body[unit]) > 1):
            continue
        # Editing an unrelated paragraph shouldn't reopen a previously accepted comparison.
        if title[unit] != previous_title.get(unit) or body[unit] != previous_body.get(unit):
            return True
    return False


def require_legacy_edit_allowed(item: dict, variant: dict, fields: dict) -> None:
    """Keep exact-revision legacy updates compatible with new conflict and lock protections."""
    if all(variant.get(key) == value for key, value in fields.items()):
        return
    if has_open_conflict(item, variant["id"]):
        raise Conflict("当前稿件有待处理的协作冲突，请先处理差异")
    history = item.get("variantEdits", {}).get(variant["id"], {})
    if _locked(history) and any(key in fields and variant.get(key) != fields[key] for key in _COPY_FIELDS):
        raise Conflict("人工已锁定标题和正文，请先解锁")
    current = _copy(variant)
    if _numeric_mismatch(_copy({**variant, **fields}), current):
        raise Conflict("标题与正文数字可能不一致，请核对后保存或先通过协作编辑确认")


class Hunk(NamedTuple):
    start: int
    end: int
    replacement: tuple[str, ...]


def _changes(base: list[str], edited: list[str]) -> list[Hunk]:
    matcher = SequenceMatcher(a=base, b=edited, autojunk=False)
    return [Hunk(start, end, tuple(edited[left:right]))
            for kind, start, end, left, right in matcher.get_opcodes() if kind != "equal"]


def _intersects(left: Hunk, right: Hunk) -> bool:
    if left.start == left.end:
        return right.start == left.start if right.start == right.end else right.start < left.start < right.end
    if right.start == right.end:
        return left.start < right.start < left.end
    return max(left.start, right.start) < min(left.end, right.end)


def _merge_clauses(base: str, left: str, right: str) -> str | None:
    """Only join independent clauses with unchanged boundaries, never fragments of a fact."""
    if any(re.search(r"\d|[〇零一二三四五六七八九十百千万亿][年月日号点时分元人个]|周[一二三四五六日天末]|https?://",
                     line, re.I) for line in (base, left, right)):
        return None
    parts = [re.split(r"([。！？；，!?;,])", line) for line in (base, left, right)]
    if any(row[1::2] != parts[0][1::2] for row in parts[1:]):
        return None
    result = []
    for old, a, b in zip(*parts):
        if old != a and b not in (old, a):
            return None
        result.append(a if old == b else b)
    return "".join(result)


def _source_review(old: dict, current: dict, incoming: dict) -> bool:
    """A citation edit cannot silently follow a concurrent change to its claim."""
    base, left, right = (row["body"] for row in (old, current, incoming))
    if left == right or not re.search(r"https?://|出处[：:]|来源[：:]", base + left + right, re.I):
        return False
    if (current["title"] != old["title"] and right != base
            or incoming["title"] != old["title"] and left != base):
        return True
    if left == base or right == base:
        return False
    paragraphs = [re.split(r"\r?\n(?:[ \t]*\r?\n)+", body) for body in (base, left, right)]
    if len({len(rows) for rows in paragraphs}) != 1:
        # Paragraph indexes after insertion/deletion cannot safely identify a claim.
        return True
    for original, a, b in zip(*paragraphs):
        if original != a and original != b and a != b and re.search(
            r"https?://|出处[：:]|来源[：:]", original + a + b, re.I
        ):
            return True
    return False


def _propose_citation(base: str, left: str, right: str) -> str | None:
    """Only for manual review. A final line gains a newline when a citation is appended."""
    for cited, edited in ((left, right), (right, left)):
        if not cited.startswith(base):
            continue
        addition = cited[len(base):]
        if re.fullmatch(r"\r?\n出处：https?://\S+", addition) and addition.strip() not in edited.splitlines():
            return edited + addition
    return None


def _requires_source_check(conflict: dict) -> bool:
    # Re-evaluate open conflicts created before the citation check was added.
    return conflict.get("sourceReviewRequired") or _source_review(
        conflict["base"], conflict["current"], conflict["incoming"]
    )


def _merge_text(base: str, current: str, incoming: str, *, multiline: bool) -> str | None:
    if incoming == base or incoming == current:
        return current
    if current == base:
        return incoming
    if not multiline:
        return None
    lines = base.splitlines(keepends=True)
    current_lines, incoming_lines = current.splitlines(keepends=True), incoming.splitlines(keepends=True)
    if len(lines) == len(current_lines) == len(incoming_lines):
        # Position is unambiguous for repeated paragraphs edited in place.
        merged = []
        for old, left, right in zip(lines, current_lines, incoming_lines):
            if old != left and right not in (old, left):
                clause = _merge_clauses(old, left, right)
                if clause is None:
                    return None
                merged.append(clause)
            else:
                merged.append(left if old == right else right)
        return "".join(merged)
    # Bound quadratic diff work on long documents with repeated lines.
    if max(len(lines), len(current_lines), len(incoming_lines)) > 4000:
        return None
    ours = _changes(lines, current_lines)
    theirs = _changes(lines, incoming_lines)
    if any(left != right and _intersects(left, right) for left in ours for right in theirs):
        return None
    merged = []
    cursor = 0
    for hunk in sorted(set(ours + theirs)):
        merged.extend(lines[cursor:hunk.start])
        merged.extend(hunk.replacement)
        cursor = hunk.end
    merged.extend(lines[cursor:])
    return "".join(merged)


def _copy(variant: dict) -> dict:
    return {key: variant.get(key, "") for key in _COPY_FIELDS}


def _normalize(title: str | None, body: str | None, base: dict) -> dict:
    values = {}
    for key, value, limit in (("title", title, 1000), ("body", body, 100000)):
        if value is None:
            value = base.get(key, "")
        if not isinstance(value, str) or len(value) > limit:
            raise Conflict(f"{key} 超出稿件长度限制")
        values[key] = article_text(value)
    if not any(value.strip() for value in values.values()):
        raise Conflict("标题或正文不能为空")
    return values


def _start(item: dict, variant_id: str, *, actor: str, actor_kind: str, request_id: str,
           base_revision: int, kind: str, rationale: str, payload: dict):
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
        raise Conflict("请提供有效的操作编号")
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 256 or actor_kind not in {"human", "agent"}:
        raise Conflict("请提供有效的操作主体")
    if type(base_revision) is not int or base_revision < 1:
        raise Conflict("请提供有效的稿件版本号")
    if not isinstance(rationale, str) or len(rationale) > 4000:
        raise Conflict("变更依据超出长度限制")
    variant = _variant(item, variant_id)
    request = dict(requestId=request_id, actor=actor, actorKind=actor_kind,
                   kind=kind, rationale=rationale, baseRevision=base_revision, payload=payload)
    history = _history(item, variant)
    if item.get("creationReceipt", {}).get("requestId") == request_id:
        raise Conflict("操作编号已被创建请求使用")
    for owner, other in item.get("variantEdits", {}).items():
        previous = other["operations"].get(request_id)
        if previous is None:
            continue
        if owner != variant_id or any(previous.get(key) != value for key, value in request.items()):
            raise Conflict("操作编号已被不同请求使用")
        return variant, history, request, deepcopy(previous["result"])
    if variant.get("status") == "published" or item.get("latestId", item["id"]) != item["id"]:
        raise Conflict("已发布或历史版本保留原始记录，请另存新版本")
    _check_open_history(history)
    record_revision(item, variant)
    return variant, history, request, None


def _finish(history: dict, request: dict, variant: dict, status: str, *,
            content_changed: bool = False, review_invalidated: bool = False, **extra) -> dict:
    result = dict(status=status, revision=variant["revision"], variantId=variant["id"],
                  requestId=request["requestId"], contentChanged=content_changed,
                  reviewInvalidated=review_invalidated, **extra)
    history["operations"][request["requestId"]] = {
        **deepcopy(request), "createdAt": _now(), "result": deepcopy(result),
    }
    return result


def _base(history: dict, variant: dict, revision: int) -> dict:
    base = history["snapshots"].get(str(revision))
    if (not base or base["id"] != variant["id"] or base.get("revision") != revision
            or revision > variant["revision"]):
        raise Conflict("共同版本不可用，请刷新当前稿件后重新提交")
    if base.get("status") == "published":
        raise Conflict("已发布版本保留原始记录，请另存新稿")
    if any(base.get(key) != variant.get(key) for key in _OWNER_FIELDS):
        raise Conflict("稿件平台或账号归属已变更，请检查新归属并重新编辑")
    return base


def _advance(item: dict, variant: dict, *, invalidate: bool = True, values: dict | None = None):
    record_revision(item, variant)
    if invalidate:
        variant.update(status="draft", date="", time="", url="", scheduleId="", scheduleRevision="",
                       packagePath="", reviewedAt="", receiptId="", receiptSource="")
    if values is not None:
        variant.update(values)
    variant.update(revision=variant["revision"] + 1, updatedAt=_now())
    record_revision(item, variant)


MEDIA_FIELDS = ("media", "mediaHashes", "coverMissing", "placements", "captions", "imageEvidence", "visualReview")


def _editorial_copy(row: dict, item: dict) -> dict:
    return {
        **_copy(row),
        "summary": row.get("summary", item.get("metadata", {}).get("summary")) or "",
        **{key: deepcopy(row.get(key)) for key in MEDIA_FIELDS},
    }


def _merge_media(old, current, incoming):
    """Merge cover and inline assets separately. Never join a credit to different bytes."""
    disputed = []

    def pick(label, base, left, right):
        if left == base:
            return right
        if right not in (base, left):
            disputed.append(label)
        return left

    rows = old, current, incoming
    covers, bodies = [], []
    for row in rows:
        if len(row["media"] or []) != len(row["mediaHashes"] or []):
            raise Conflict("历史配图缺少文件指纹，请先核对原图")
        assets = list(zip(row["media"] or [], row["mediaHashes"] or []))
        offset = 0 if row["coverMissing"] else 1
        covers.append(assets[:offset])
        bodies.append(assets[offset:])
    cover = pick("cover", *covers)
    if len(set(map(len, bodies))) == 1:
        inline = [pick("media", *slot) for slot in zip(*bodies)]
    else:
        inline = pick("media", *bodies)
    media = [path for path, _ in cover + inline]
    values = dict(media=media, mediaHashes=[digest for _, digest in cover + inline],
                  coverMissing=True if media and not cover else None)
    if len(set(media)) != len(media) or len(media) > 32:
        disputed.append("media")
    for key in ("placements", "captions", "imageEvidence"):
        maps = [row.get(key) or {} for row in rows]
        allowed = set(media if key == "imageEvidence" else media[len(cover):])
        merged = {}
        for path in set().union(*maps):
            value = pick(key, *(data.get(path) for data in maps))
            if value is not None:
                if path not in allowed:
                    disputed.append(key)
                else:
                    merged[path] = value
        values[key] = merged or None
    values["visualReview"] = pick("visualReview", *(row["visualReview"] for row in rows))
    if not any(all(values[k] == row[k] for k in ("mediaHashes", "placements", "visualReview")) for row in rows):
        values["visualReview"] = None
    if disputed:
        # A contested replacement and its credits stay together until a person chooses.
        values = {key: current[key] for key in MEDIA_FIELDS}
    return values, sorted(set(disputed))


def apply_edit(item: dict, variant_id: str, *, actor: str, request_id: str, base_revision: int,
               title: str | None = None, body: str | None = None, rationale: str = "",
               actor_kind: str = "human", source: str | None = None,
               fields: dict | None = None, prepare=None) -> dict:
    payload = {"title": title, "body": body}
    if fields:
        if actor_kind != "human" or not prepare:
            raise Conflict("配图和摘要需要人工修改")
        payload["fields"] = fields
    if source is not None:
        payload["source"] = source
    variant, history, request, replay = _start(
        item, variant_id, actor=actor, actor_kind=actor_kind, request_id=request_id,
        base_revision=base_revision, kind="edit", rationale=rationale, payload=payload,
    )
    if replay is not None:
        return replay
    base = _base(history, variant, base_revision)
    incoming = _normalize(title, body, base)
    old, current = _copy(base), _copy(variant)
    context_changed = any(base.get(k) != variant.get(k) for k in (*MEDIA_FIELDS, "summary"))
    extended = bool(fields or context_changed or variant.get("media") or variant.get("summary"))
    if extended:
        old, current = _editorial_copy(base, item), _editorial_copy(variant, item)
        incoming = {**old, **incoming}
        if fields:
            incoming.update(prepare(base, incoming, fields))
    if incoming == old or incoming == current:
        return _finish(history, request, variant, "unchanged")
    proposed = {key: _merge_text(old[key], current[key], incoming[key], multiline=key == "body")
                for key in _COPY_FIELDS}
    disputes = []
    if extended:
        proposed["summary"] = _merge_text(old["summary"], current["summary"], incoming["summary"], multiline=False)
        media, disputes = _merge_media(old, current, incoming)
        proposed.update(media)
    review_source = _source_review(old, current, incoming)
    if review_source and proposed["body"] is None:
        proposed["body"] = _propose_citation(old["body"], current["body"], incoming["body"])
    reason = None
    if _locked(history) and _copy(incoming) != _copy(old):
        reason = "locked_content"
    elif has_open_conflict(item, variant_id):
        reason = "pending_conflict"
    elif any(base.get(key) != variant.get(key) for key in ("tags", "format", "mode", "skill", "requestOnly")) or (
        context_changed and not fields and prepare is None
    ):
        reason = "changed_context"
    elif review_source:
        reason = "source_review"
    elif disputes:
        reason = "overlapping_media"
    elif extended and proposed["summary"] is None:
        reason = "overlapping_summary"
    elif any(proposed[k] is None for k in _COPY_FIELDS):
        reason = "overlapping_text"
    elif len(proposed["body"]) > 100000:
        reason = "merged_too_long"
    elif base_revision != variant["revision"] and proposed.get("placements") and max(
        proposed["placements"].values()
    ) > (len(re.split(r"\r?\n(?:[ \t]*\r?\n)+", proposed["body"].strip())) if proposed["body"].strip() else 0):
        reason = "overlapping_media"
    elif _numeric_mismatch(proposed, current):
        reason = "numeric_mismatch"
    elif (current["title"] != old["title"] and incoming["body"] != old["body"]
          or current["body"] != old["body"] and incoming["title"] != old["title"]):
        # Disjoint fields may still describe one fact without matching numeric units.
        reason = "cross_field_review"
    if not reason and not any(proposed[k].strip() for k in _COPY_FIELDS):
        reason = "empty_copy"
    if reason:
        conflict_id = request_id
        history["conflicts"][conflict_id] = {
            "id": conflict_id, "status": "open", "reason": reason,
            "baseRevision": base_revision, "currentRevision": variant["revision"],
            "base": old, "current": current, "incoming": incoming, "proposed": proposed,
            "disputedFields": disputes, "sourceReviewRequired": review_source,
            "actor": actor, "actorKind": actor_kind, "createdAt": _now(), "rationale": rationale,
        }
        _advance(item, variant)
        return _finish(history, request, variant, "conflict", review_invalidated=True, conflictId=conflict_id)
    changed = proposed != current
    status = "merged" if base_revision != variant["revision"] else "applied"
    if changed:
        _advance(item, variant, values=proposed)
    return _finish(history, request, variant, status if changed else "unchanged",
                   content_changed=changed, review_invalidated=changed)


def _require_exact(variant: dict, base_revision: int) -> None:
    if variant["revision"] != base_revision:
        raise Conflict("此版本已被其他窗口或 Agent 更新，请刷新后再编辑")


def _require_human(actor_kind: str) -> None:
    if actor_kind != "human":
        raise Conflict("该操作需要人工决定")


def resolve_edit(item: dict, variant_id: str, *, actor: str, request_id: str, base_revision: int,
                 conflict_id: str, decision: str, title: str | None = None, body: str | None = None,
                 rationale: str = "", actor_kind: str = "human", summary: str | None = None,
                 media_choice: str | None = None, placements: dict | None = None,
                 source_checked: bool = False) -> dict:
    _require_human(actor_kind)
    extra = {k: v for k, v in dict(summary=summary, mediaChoice=media_choice, placements=placements).items()
             if v is not None}
    if extra and decision != "manual":
        raise Conflict("请使用手动合并确认配图和摘要")
    variant, history, request, replay = _start(
        item, variant_id, actor=actor, actor_kind=actor_kind, request_id=request_id,
        base_revision=base_revision, kind="resolve", rationale=rationale,
        payload={"conflictId": conflict_id, "decision": decision, "title": title, "body": body, **extra,
                 **({"sourceChecked": True} if source_checked else {})},
    )
    if replay is not None:
        return replay
    _require_exact(variant, base_revision)
    conflict = history["conflicts"].get(conflict_id)
    if not conflict or conflict["status"] != "open":
        raise Conflict("协作冲突不存在或已处理")
    first = next(row for row in history["conflicts"].values() if row["status"] == "open")
    if conflict is not first:
        raise Conflict("请按提出顺序逐一处理协作冲突")
    verify_source = _requires_source_check(conflict)
    if verify_source and decision != "current" and (decision != "manual" or source_checked is not True):
        raise Conflict("请手动核对合并稿中的事实与出处后再确认")
    if source_checked and not (verify_source and decision == "manual"):
        raise Conflict("仅可为本次手动合并记录出处核对")
    extended = "media" in conflict["current"]
    current = _editorial_copy(variant, item) if extended else _copy(variant)
    if extra and not extended:
        raise Conflict("本次冲突仅涉及标题和正文")
    if decision == "current":
        values = current
    elif decision == "incoming":
        if current != conflict["current"]:
            raise Conflict("当前正文已变化，或摘要、配图有修改，请人工合并双方内容")
        values = deepcopy(conflict["incoming"])
        if extended:
            # Keep independent edits when accepting the candidate's disputed fields.
            for key in (*_COPY_FIELDS, "summary"):
                if conflict["proposed"][key] is not None and conflict["reason"] in (
                    "overlapping_media", "overlapping_summary", "overlapping_text"
                ):
                    values[key] = conflict["proposed"][key]
            if not conflict.get("disputedFields"):
                values.update({k: conflict["proposed"][k] for k in MEDIA_FIELDS})
    elif decision == "manual":
        if title is None or body is None:
            raise Conflict("请提供人工确认后的标题和正文")
        values = _normalize(title, body, current)
        if extended:
            if media_choice not in (None, "current", "base", "incoming", "proposed"):
                raise Conflict("请选择配图版本")
            if media_choice == "proposed" and current != conflict["current"]:
                raise Conflict("当前稿件已变化，请重新选择配图版本")
            selected = current if media_choice in (None, "current") else conflict[media_choice]
            values.update({key: deepcopy(selected[key]) for key in MEDIA_FIELDS})
            values["summary"] = current["summary"] if summary is None else summary
            if placements is not None and placements != (values["placements"] or {}):
                values.update(placements=placements or None, visualReview=None)
    else:
        raise Conflict("请选择保留当前版本、采用对方版本或人工合并")
    changed = values != current
    if _copy(values) != _copy(current) and _locked(history):
        raise Conflict("人工已锁定标题和正文，请先解锁")
    _advance(item, variant, values=values)
    if source_checked:
        conflict["sourceChecked"] = True
    conflict.update(status="resolved", decision=decision, resolvedAt=_now(), resolvedBy=actor,
                    resolvedRevision=variant["revision"], resolution=deepcopy(values), resolutionRationale=rationale)
    return _finish(history, request, variant, "resolved", content_changed=changed, review_invalidated=True,
                   conflictId=conflict_id)


def set_edit_lock(item: dict, variant_id: str, *, actor: str, request_id: str, base_revision: int,
                  locked: bool, rationale: str = "", actor_kind: str = "human") -> dict:
    _require_human(actor_kind)
    if type(locked) is not bool:
        raise Conflict("锁定状态无效")
    variant, history, request, replay = _start(
        item, variant_id, actor=actor, actor_kind=actor_kind, request_id=request_id,
        base_revision=base_revision, kind="lock", rationale=rationale, payload={"locked": locked},
    )
    if replay is not None:
        return replay
    _require_exact(variant, base_revision)
    if locked != _locked(history):
        history["lock"] = dict(locked=locked, actor=actor, at=_now(), requestId=request_id)
        # A lock changes protection, not reviewed editorial content. Keep its approval.
        _advance(item, variant, invalidate=False)
        return _finish(history, request, variant, "locked" if locked else "unlocked")
    return _finish(history, request, variant, "unchanged")


def undo_edit(item: dict, variant_id: str, *, actor: str, request_id: str, base_revision: int,
              target_revision: int, rationale: str = "", actor_kind: str = "human") -> dict:
    _require_human(actor_kind)
    if type(target_revision) is not int or target_revision < 1:
        raise Conflict("请提供有效的目标版本号")
    variant, history, request, replay = _start(
        item, variant_id, actor=actor, actor_kind=actor_kind, request_id=request_id,
        base_revision=base_revision, kind="undo", rationale=rationale, payload={"targetRevision": target_revision},
    )
    if replay is not None:
        return replay
    _require_exact(variant, base_revision)
    target = _base(history, variant, target_revision)
    if any(target.get(key) != variant.get(key) for key in _CONTEXT_FIELDS):
        raise Conflict("目标修订的素材或内容设置已变化，请人工复核后编辑")
    values = _copy(target)
    if values == _copy(variant):
        return _finish(history, request, variant, "unchanged")
    require_legacy_edit_allowed(item, variant, values)
    _advance(item, variant, values=values)
    return _finish(history, request, variant, "undone", content_changed=True, review_invalidated=True)
