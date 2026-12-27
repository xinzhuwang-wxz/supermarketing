"""Evaluate an immutable manuscript against its pinned writing contract and media bytes."""

from hashlib import sha256
from ipaddress import ip_address
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

from .generation_contract import evaluate_contract, file_artifacts
from .generation_evidence import substantive, valid_visual_reason, visible_body


class InvalidLayout(ValueError):
    """A placement or caption does not belong to this exact article."""


def explicit_cover_gap(item, fields):
    """Native creation records specify whether the first media file is a cover."""
    return bool(fields.get("coverMissing"))


def configured(contract):
    return bool(
        contract
        and (
            contract.get("requirements")
            or contract.get("gaps")
            or contract.get("conflicts")
        )
    )


def article_layout(item: dict, fields: dict, *, missing_cover=explicit_cover_gap):
    """Match immutable source credits by path and original content digest."""
    if fields["platform"] != "wechat-oa" or fields["format"] != "article":
        if (
            fields.get("placements")
            or fields.get("captions")
            or fields.get("coverMissing")
        ):
            raise InvalidLayout("仅公众号文章支持段落配图")
        return None, None
    credits = original_credits(item, fields)
    media = fields["media"]
    inline = media if missing_cover(item, fields) else media[1:]
    overrides = fields.get("captions") or {}
    if not overrides.keys() <= set(inline):
        raise InvalidLayout("图注只能对应当前正文配图")
    body = fields["body"].strip()
    count = len(re.split(r"\r?\n(?:[ \t]*\r?\n)+", body)) if body else 0
    positions = fields.get("placements") or {}
    if not positions.keys() <= set(inline) or any(
        not 0 <= pos <= count for pos in positions.values()
    ):
        raise InvalidLayout("配图不属于当前正文或指定的段落不存在")
    output, captions = {}, {}
    contract = fields.get("generationContract") or item.get("generationContract") or {}
    require_position = any(rule["kind"] == "placements" for rule in contract.get("requirements", []))
    for path in inline:
        credit = credits.get(path, {})
        pos = positions.get(path, credit.get("after"))
        if require_position and (type(pos) is not int or not 0 < pos <= count):
            pos = 0
        output[path] = pos if type(pos) is int and 0 <= pos <= count else count
        caption = overrides.get(path, credit.get("caption") or credit.get("alt"))
        if isinstance(caption, str) and caption:
            captions[path] = caption
    return output, captions


def image_source(value, digest):
    """An editorial media credit can identify local bytes. It never counts as an article citation."""
    if isinstance(value, dict):
        if (
            value.get("enabled", True) is not True
            or value.get("revoked", False) is not False
            or value.get("verified", True) is not True
            or value.get("licenseStatus", "authorized")
            not in ("authorized", "owned", "licensed", "granted")
        ):
            return ""
        value = value.get("url", "")
    if not isinstance(value, str):
        return ""
    if re.match(
        r"(?i)^(?:本机生成|本地生成|手工原创|本人原创|作者原创|自主绘制|原创制图|自制图表|imagegen\b|内置\s*imagegen\b)",
        value.strip(),
    ):
        return {"id": digest, "label": value.strip()}
    return value


def visual_evidence(item, row, *, missing_cover=explicit_cover_gap):
    visual = row.get("visualReview")
    if not visual or row.get("format") != "article":
        return []
    reason = visual["reason"].strip()
    if not valid_visual_reason(reason):
        return []
    positions, _ = article_layout(item, row, missing_cover=missing_cover)
    paragraphs = re.split(r"\r?\n(?:[ \t]*\r?\n)+", row["body"].strip())
    originals = []
    for name, signature in zip(row["media"], row.get("mediaHashes", [])):
        pos = (positions or {}).get(name, 0)
        if 0 < pos <= len(paragraphs) and visible_body(
            paragraphs[pos - 1], row["title"]
        ):
            originals.append(signature)
    if not originals:
        return []
    return [
        {
            "name": "visual_review.json",
            "role": "review",
            "content": json.dumps(
                {"kind": visual["kind"], "reason": reason, "originals": originals},
                ensure_ascii=False,
            ),
        }
    ]


def public_url(value):
    """Validate the offline citation format. This never resolves or opens a URL."""
    if not isinstance(value, str) or re.search(r"""[\s<>"'\\\x00-\x1f\x7f]""", value):
        return False
    try:
        url = urlsplit(value)
        if (
            url.scheme not in ("https", "http")
            or not url.hostname
            or url.port == 0
            or "@" in url.netloc
        ):
            return False
        host = url.hostname.rstrip(".").encode("idna").decode("ascii")
        if "." not in host or host.endswith((".local", ".localhost", ".internal")):
            return False
        try:
            if not ip_address(host).is_global:
                return False
        except ValueError:
            if not re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*", host
            ):
                return False
        return not any(
            k.casefold()
            in {
                "access_token",
                "key",
                "token",
                "secret",
                "signature",
                "password",
                "auth",
                "cookie",
            }
            for k, _ in parse_qsl(url.query, keep_blank_values=True)
        )
    except ValueError:
        return False


def article_citations(body, *, footer_only=False):
    """Use the editor's named source lines within the first source section only."""
    clean = re.sub(
        r"(?is)<!--.*?(?:-->|\Z)|<(script|style|pre|code)\b[^>]*>.*?(?:</\1>|\Z)",
        "",
        body,
    )
    clean = re.sub(
        r"(?ms)^[ \t]*(```|~~~)[^\n]*\n.*?(?:^[ \t]*\1[^\n]*$|\Z)", "", clean
    )
    split = re.split(r"(?m)^##[ \t]+来源[ \t]*\r?$", clean, maxsplit=1)
    links = []
    if len(split) == 2:
        section = re.split(r"(?m)^#{1,6}[ \t]+", split[1], maxsplit=1)[0]
        if footer_only and section != split[1]:
            return []
        for line in section.splitlines():
            match = re.fullmatch(r"(.+?)[ \t]+·[ \t]+(https?://\S+)", line.strip())
            if match and substantive(match[1]) and public_url(match[2]):
                links.append(match[2])
            elif footer_only and line.strip():
                return []
    if not footer_only:
        links.extend(
            link
            for link in re.findall(r"(?m)^出处：[ \t]*(https?://\S+)[ \t]*\r?$", clean)
            if public_url(link)
        )
    return list(dict.fromkeys(links))


def _article_sources(item, row):
    contract = row.get("generationContract") or item.get("generationContract") or {}
    workflow = contract.get("workflow") or {}
    strict = (
        workflow.get("method") in {"article", "brief"}
        or any(
            r["kind"] == "required" and r.get("value", "").strip() == "## 来源"
            for r in contract.get("requirements", [])
        )
    )
    listed = article_citations(row.get("body", ""), footer_only=strict)
    # Only the owning workflow can supply the source registry. Free-form metadata
    # and the model's own verdict never add a citation.
    if workflow and workflow.get("kind") != "ordinaryDraft":
        meta = item.get("metadata") or {}
        material = meta.get("sources", [])
        if not isinstance(material, list):
            return []
        return [
            s["url"] for s in material if isinstance(s, dict) and s.get("url") in listed
        ]
    return sorted(listed)


def media_hashes(row):
    return dict(zip(row.get("media", []), row.get("mediaHashes", [])))


def original_hashes(item):
    # Older workflow receipts kept the signature with each imported image.
    # Never let user-supplied metadata override hashes measured by the store.
    if "mediaHashes" in item or not item.get("creationReceipt"):
        return media_hashes(item)
    images = (item.get("metadata") or {}).get("images")
    return {
        path: credit["sha256"]
        for path, credit in zip(
            item.get("media", []), images if isinstance(images, list) else []
        )
        if isinstance(credit, dict) and isinstance(credit.get("sha256"), str)
    }


def original_credits(item, row):
    """Credits from the original belong to the exact bytes accepted at intake."""
    images = (item.get("metadata") or {}).get("images")
    original = original_hashes(item)
    current = media_hashes(row)
    return {
        name: info
        for name, info in zip(
            item.get("media", []), images if isinstance(images, list) else []
        )
        if isinstance(info, dict)
        and original.get(name)
        and original[name] == current.get(name)
        and info.get("sha256", original[name]) == original[name]
    }


def retain_image_evidence(item, previous, fields, *, missing_cover=explicit_cover_gap):
    """Do not accept an editor's implicit or echoed credits when a path changes content."""
    before = {**original_hashes(item), **media_hashes(previous or {})}
    known = set(item.get("media", [])) | set((previous or {}).get("media", []))
    current = media_hashes(fields)
    replaced = {p for p in current if p in known and current[p] != before.get(p)}
    if previous and "imageEvidence" not in fields and previous.get("imageEvidence"):
        fields["imageEvidence"] = {
            p: value
            for p, value in previous["imageEvidence"].items()
            if p in current and p not in replaced
        }
    if replaced:
        # Explicit blanks prevent readers falling back to source metadata by path.
        fields["visualReview"] = None
        credits = fields.setdefault("imageEvidence", {})
        for path in replaced:
            credits[path] = {"source": "", "license": ""}
            if (
                fields["platform"] == "wechat-oa"
                and fields["format"] == "article"
                and (path != fields["media"][0] or missing_cover(item, fields))
            ):
                fields["captions"] = {**(fields.get("captions") or {}), path: ""}


def _evidence(item, row, outputs, *, missing_cover=explicit_cover_gap):
    credits = original_credits(item, row)
    hashes = media_hashes(row)
    files = row.get("media", [])
    artifacts = list(file_artifacts(outputs, files))
    positions, captions = {}, {}
    if row.get("platform") == "wechat-oa" and row.get("format") == "article":
        positions, captions = article_layout(item, row, missing_cover=missing_cover)
    placements = []
    for index, (path, file) in enumerate(zip(files, artifacts)):
        cover = (
            not index
            and row.get("format") in ("article", "image")
            and not missing_cover(item, row)
        )
        file["role"] = "cover" if cover else "body"
        file["path"] = path
        if (
            path in (positions or {})
            and hashes.get(path) == sha256(file["content"]).hexdigest()
        ):
            credit = (row.get("imageEvidence") or {}).get(path, credits.get(path, {}))
            placements.append(
                dict(
                    path=path,
                    name=Path(path).name,
                    position=positions[path],
                    after=positions[path],
                    caption=(captions or {}).get(path, ""),
                    sha256=hashes[path],
                    **{
                        key: credit[key]
                        for key in ("licenseStatus", "enabled", "revoked")
                        if key in credit
                    },
                    source=image_source(credit.get("source", ""), hashes[path]),
                    license=credit.get("license", ""),
                )
            )
    evidence = item.get("generationEvidence", [])
    if "visualReview" in row:
        evidence = [
            extra for extra in evidence if extra["name"] != "visual_review.json"
        ] + visual_evidence(item, row, missing_cover=missing_cover)
    for extra in evidence:
        if extra["name"] == "visual_review.json":
            checked = json.loads(extra["content"]).get("originals")
            current = [
                sha256(f["content"]).hexdigest()
                for f in artifacts
                if f["role"] == "body"
            ]
            if sorted(checked or []) != sorted(current):
                continue
        artifacts.append({**extra, "content": extra["content"].encode("utf-8")})
    return artifacts, placements, _article_sources(item, row)


def stored_document(item, variant):
    """Only the actual variant record can satisfy a stored-text requirement."""
    if (
        not variant.get("revision")
        or variant.get("requestOnly")
        or not any(row is variant for row in item.get("variants", []))
    ):
        return None
    return {"name": "body.md", "content": variant["body"].encode("utf-8")}


def _unbound_primary(variant, contract):
    # A historical lookup must never load today's skill or attest a past job
    # against a primary declaration that was not activated at submission time.
    if variant.get("mode") != "skill" or contract.get("primarySkill"):
        return False
    skill = variant.get("skill", "")
    for item in contract.get("skills", []):
        if (
            item["name"] in (skill, "skill-" + skill)
            and "generation.json" in item["files"]
        ):
            try:
                return isinstance(json.loads(item["files"]["generation.json"]), dict)
            except ValueError:
                return True
    return False


def _missing_primary():
    return dict(
        id="unbound-primary",
        mode="hard",
        source="稿件库",
        kind="snapshot",
        status="blocked",
        message="历史改写未记录主技能的交付要求，请保留原结果并另建技能版本核对",
    )


def assess(item, variant, outputs: Path, *, review=None, missing_cover=explicit_cover_gap):
    contract = variant.get("generationContract") or item.get("generationContract")
    if not contract:
        return None
    artifacts, placements, sources = (
        _evidence(item, variant, outputs, missing_cover=missing_cover) if configured(contract) else ([], [], [])
    )
    identity = {
        "manuscript": item.get("id", ""),
        "id": variant.get("id", ""),
        "revision": variant.get("generationRevision", variant.get("revision")),
        "tags": variant.get("tags", ""),
        "format": variant.get("format", ""),
        "media": variant.get("media", []),
        "mediaHashes": variant.get("mediaHashes", []),
    }
    report = evaluate_contract(
        contract,
        body=variant["body"],
        title=variant["title"],
        artifacts=artifacts,
        placements=placements,
        sources=sources,
        revision=identity,
        stored_document=stored_document(item, variant),
        review=review,
        summary=variant.get("summary", item.get("metadata", {}).get("summary", "")),
    )
    if _unbound_primary(variant, contract):
        report["status"] = "blocked"
        report["checks"].append(_missing_primary())
    for check in report["checks"]:
        if check["kind"] == "sources" and check["status"] in ("review", "blocked"):
            if check["actual"] < check["expected"].get("min", 0):
                check["message"] += (
                    " 请在文末单列「## 来源」，每行填写「作者或材料名 · https://公开原链」。重复链接只计一次。"
                )
                if contract.get("workflow") and contract["workflow"].get("kind") != "ordinaryDraft":
                    check["message"] += " 采编稿须使用本轮原材料中的链接。"
            else:
                check["message"] += " 请对照来源上限，保留支撑正文的必要原链。"
    if (
        configured(contract)
        and variant.get("mediaHashes")
        and [row["digest"] for row in report["artifacts"][: len(variant["media"])]]
        != variant["mediaHashes"]
    ):
        report["status"] = "blocked"
        report["checks"].append(
            dict(
                id="unverified-media",
                mode="hard",
                source="稿件库",
                kind="artifact",
                status="blocked",
                message="素材与保存时不一致，请重新选择并保存",
            )
        )
    return report


def reset(item, row, outputs, *, missing_cover=explicit_cover_gap):
    row.pop("generationReview", None)
    row["generationRevision"] = row["revision"]
    if "visualReview" in row:
        row["generationEvidence"] = visual_evidence(item, row, missing_cover=missing_cover)
    row["generationReport"] = assess(item, row, outputs, missing_cover=missing_cover)
