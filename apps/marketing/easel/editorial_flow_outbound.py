"""Minimum public material projections for one explicitly approved Ark editorial operation."""

from __future__ import annotations

import re


_PRIVATE = re.compile(
    r"(?i)(?:[a-z]:[\\/]|/(?:Users|home|private|var|tmp|srv|opt|etc|mnt|root|Volumes|Applications|usr|Library)/|~/)[^\s`，。；）]+"
    r"|(?:https?://|www\.)[^\s`，。；）]+"
    r"|[\w.+-]+@[a-z\d.-]+\.[a-z]{2,}"
    r"|(?<![\da-z])(?:\+?86[ -]?)?1[3-9]\d{9}(?!\d)"
    r"|\b[0-9a-z_-]{20,}\b"
    r"|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b"
    r"|(?:bearer\s+|(?:access[_-]?token|api[_-]?key|password|secret|cookie|令牌|密钥|密码)\s*[:=：]\s*)[^\s，。；]+"
    r"|(?:scheduled|day|cloud)-\d{4}-\d{2}-\d{2}[^\s]*"
)


def redact(text):
    return _PRIVATE.sub("〔已隐去〕", text)


def _fields(data, keys):
    return {k: redact(data[k]) for k in keys.split() if isinstance(data.get(k), str)}


def _sources(rows):
    origins = {}
    authors = {}
    result = []
    for row in rows:
        # Preserve common origins and independent speakers without forwarding IDs, URLs or user handles.
        source = _fields(row, "title text role published visibility language locator kind")
        source["origin"] = origins.setdefault(row["origin"], len(origins) + 1)
        source["author"] = authors.setdefault(row["author"], len(authors) + 1)
        result.append(source)
    return result


def _draft(data):
    out = _fields(data, "title summary")
    if isinstance(data.get("visual_review"), dict):
        out["visual_review"] = _fields(data["visual_review"], "kind reason")
    out["imagePlan"] = [
        dict(
            _fields(p, "kind caption visual"),
            **{k: p[k] for k in ("source", "after") if type(p.get(k)) is int},
        )
        for p in data.get("imagePlan", [])
        if isinstance(p, dict)
    ]
    out["paragraphs"] = [redact(p) for p in data.get("paragraphs", []) if isinstance(p, str)]
    out["titleRefs"] = [i for i in data.get("titleRefs", []) if type(i) is int]
    out["refs"] = [
        [i for i in indices if type(i) is int]
        for indices in data.get("refs", [])
        if isinstance(indices, list)
    ]
    return out


def _visuals(data):
    result = {
        "images": [
            dict(
                _fields(image, "role caption"),
                after=image.get("after") if type(image.get("after")) is int else None,
            )
            for image in data.get("images", [])
            if isinstance(image, dict)
        ]
    }
    chart = data.get("chart")
    if isinstance(chart, dict):
        fields = _fields(chart, "period unit")
        fields.update({k: chart[k] for k in ("source", "denominator") if type(chart.get(k)) is int})
        fields["points"] = [
            dict(_fields(p, "label"), value=p["value"])
            for p in chart.get("points", [])
            if isinstance(p, dict) and type(p.get("value")) is int
        ]
        result["chart"] = fields
    return result


def verified_visuals(audit):
    """Produce local handoff facts only. Never include artifact paths, IDs, hashes or license text."""
    report = audit["generationReport"]
    originals = {
        row["digest"]
        for row in report["artifacts"]
        if row["role"] == "body" and row["kind"] == "image" and row["size"] > 0
    }
    images = []
    for row in audit["verifiedImages"]:
        if row["sha256"] not in originals or report["status"] == "blocked":
            raise ValueError("正文图片未通过本版实物检查")
        purpose = row["purpose"]
        if purpose not in ("chart", "illustration", "evidence"):
            raise ValueError("请重新核对图片用途")
        images.append(
            dict(
                role="body",
                purpose=purpose,
                after=row["position"],
                fileVerified=True,
                captionVerified=True,
                sourceVerified=True,
                licenseVerified=True,
                sourceType="公开原链" if isinstance(row["source"], str) else "本机原创凭据",
                license="原始数据制图" if purpose == "chart" else "本版使用许可已核对",
            )
        )
    return images


def _verified_review(payload):
    # This projection is applied both at the review boundary and before external dispatch.
    draft = _draft(payload["draft"])
    draft.pop("imagePlan", None)
    images = []
    for row in payload["images"]:
        purpose = row.get("purpose")
        if purpose not in ("chart", "illustration", "evidence") or type(row.get("after")) is not int:
            raise ValueError("复核图文信息不完整")
        fields = ("fileVerified", "captionVerified", "sourceVerified", "licenseVerified")
        if not all(row.get(k) is True for k in fields) or row.get("sourceType") not in (
            "公开原链",
            "本机原创凭据",
        ):
            raise ValueError("请核对本版图片和来源")
        images.append(
            dict(
                role="body",
                purpose=purpose,
                after=row["after"],
                sourceType=row["sourceType"],
                license="原始数据制图" if purpose == "chart" else "本版使用许可已核对",
                **{k: True for k in fields},
            )
        )
    result = dict(
        draft=draft,
        sources=_sources(payload["sources"]),
        images=images,
        verifiedLayout=True,
        pixelsAvailable=False,
    )
    chart = next((r for r in images if r["purpose"] == "chart"), None)
    if chart:
        # Use only validated chart values, never model-generated image plans.
        result["chart"] = dict(_visuals(payload)["chart"], after=chart["after"])
    return result


def public_material(phase, payload):
    if phase == "review" and payload.get("verifiedLayout") is True:
        return _verified_review(payload)
    if phase == "review":
        return dict(
            draft=_draft(payload["draft"]),
            sources=_sources(payload["sources"]),
            **_visuals(payload),
        )
    story = payload["story"] if phase == "write" else payload
    result = _fields(
        story,
        "subject action object edition region genre occurred impact question topic delta contrast changed_conclusion",
    )
    result["sources"] = _sources(story["sources"])
    result["newSources"] = [n for n in story["newSources"] if type(n) is int]
    if phase == "pitch":
        result["lineup"] = [_fields(entry, "topic") for entry in story.get("lineup", [])]
    else:
        result.update(_visuals(story))
        result["preferences"] = [
            _fields(p, "field value status")
            for p in payload["preferences"]
            if p.get("status") in ("directive", "default")
            and isinstance(p.get("value"), str)
            and p.get("explicitlyShared") is True
        ]
        if payload.get("feedback"):
            prior = payload["feedback"][-1]
            result["repair"] = dict(
                draft=_draft(prior["draft"]),
                reason=_fields(prior["review"], "reason"),
                issues=[
                    redact(issue) if isinstance(issue, str) else _fields(issue, "step where reason")
                    for issue in prior["review"].get("issues", [])
                    if isinstance(issue, (str, dict))
                ],
            )
    return result
