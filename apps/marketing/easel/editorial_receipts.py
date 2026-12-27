"""Read-only ports for external evidence. The caller retains authorization and asset checks."""

from collections.abc import Callable
from dataclasses import dataclass

def _illustration(directory, outputs, scope, operation_id):
    from fastapi import HTTPException
    from .art_operations import ArtOperation

    try:
        return ArtOperation(directory, outputs, scope, None, operation_id, False).recover(lookup_only=True)
    except HTTPException as error:
        if error.status_code in (404, 409):
            return None
        raise ValueError("请核对已授权的制图请求") from error


def _notification(_manuscript_id):
    """A deployment with a notification service injects its own receipt reader."""
    return "未配置"


@dataclass(frozen=True)
class EditorialReceipts:
    illustration: Callable = _illustration
    notification: Callable = _notification


DEFAULT = EditorialReceipts()


def readers(host):
    # Graph inputs and model output cannot supply a replacement reader.
    return getattr(host, "editorial_receipts", DEFAULT)
