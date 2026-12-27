"""Evidence contract for independently reading an acknowledged official-account draft."""

from datetime import datetime
import re


WECHAT_DRAFT_EVIDENCE = "公众号草稿回执尚未与原操作和已审内容核对，保持写屏障"
_MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,512}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_READBACK_FIELDS = ("mediaId", "subject", "bindingGeneration", "contentSha256", "observedAt")


def _observed_at(text):
    if not isinstance(text, str):
        raise ValueError(WECHAT_DRAFT_EVIDENCE)
    try:
        observed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(WECHAT_DRAFT_EVIDENCE) from None
    if observed.utcoffset() is None:
        raise ValueError(WECHAT_DRAFT_EVIDENCE)
    return observed


def draft_id_for_readback(descriptor, acknowledgement):
    scoped_ids = ("accountId", "subject", "workId", "versionId", "reviewId", "requestId")
    digest = descriptor.get("draftContentSha256")
    if (
        descriptor.get("platform") != "wechat-oa" or descriptor.get("action") != "draft"
        or descriptor.get("mode") != "live"
        or any(not isinstance(value := descriptor.get(field), str) or not value.strip() for field in scoped_ids)
        or type(descriptor.get("generation")) is not int or descriptor["generation"] < 1
        or not isinstance(digest, str) or not _SHA256.fullmatch(digest)
        or not isinstance(acknowledgement, dict)
        or acknowledgement.get("requestId") != descriptor.get("requestId")
        or not isinstance(draft_id := acknowledgement.get("channelReceiptId"), str)
        or not _MEDIA_ID.fullmatch(draft_id)
    ):
        raise ValueError(WECHAT_DRAFT_EVIDENCE)
    _observed_at(acknowledgement.get("observedAt"))
    return draft_id


def validate_live_draft(descriptor, receipt):
    draft_id = draft_id_for_readback(descriptor, {
        "requestId": receipt.get("requestId"),
        "channelReceiptId": receipt.get("channelReceiptId"),
        "observedAt": receipt.get("draftAcknowledgedAt"),
    })
    proof = receipt.get("draftReadback")
    if (
        receipt.get("readbackVerified") is not True or not isinstance(proof, dict)
        or proof.get("mediaId") != draft_id or proof.get("subject") != descriptor.get("subject")
        or type(proof.get("bindingGeneration")) is not int
        or proof["bindingGeneration"] != descriptor.get("generation")
        or proof.get("contentSha256") != descriptor["draftContentSha256"]
        or proof.get("observedAt") != receipt.get("observedAt")
    ):
        raise ValueError(WECHAT_DRAFT_EVIDENCE)
    if _observed_at(proof["observedAt"]) < _observed_at(receipt["draftAcknowledgedAt"]):
        raise ValueError(WECHAT_DRAFT_EVIDENCE)


def validate_acknowledged_draft(descriptor, acknowledgement, receipt):
    draft_id = draft_id_for_readback(descriptor, acknowledgement)
    if receipt.get("requestId") != descriptor["requestId"] or receipt.get("channelReceiptId") != draft_id:
        raise ValueError(WECHAT_DRAFT_EVIDENCE)
    if "draftAcknowledgedAt" in receipt and receipt["draftAcknowledgedAt"] != acknowledgement["observedAt"]:
        raise ValueError(WECHAT_DRAFT_EVIDENCE)


def verified_draft_evidence(descriptor, acknowledgement, readback):
    draft_id = draft_id_for_readback(descriptor, acknowledgement)
    if not isinstance(readback, dict):
        raise ValueError(WECHAT_DRAFT_EVIDENCE)
    return {
        "channelReceiptId": draft_id,
        "draftAcknowledgedAt": acknowledgement["observedAt"],
        "readbackVerified": True,
        "observedAt": readback.get("observedAt"),
        "draftReadback": {field: readback.get(field) for field in _READBACK_FIELDS},
    }
