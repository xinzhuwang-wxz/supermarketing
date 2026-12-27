"""Normalize structured platform responses without inferring missing identities or dates."""

import re
from datetime import datetime, timezone

from .types import Comment, Post, post_url, profile_url

IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")


def ident(value):
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and IDENTIFIER.fullmatch(value) else None


def timestamp(value):
    if (
        type(value) is int
        or isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
    ):
        try:
            number = int(value)
            if number > 0:
                return datetime.fromtimestamp(
                    number / 1000 if number > 10**11 else number, timezone.utc
                )
        except (ValueError, OSError, OverflowError):
            pass
    return None


def title(value, length, fallback=""):
    return value.strip()[:length] or fallback if isinstance(value, str) else fallback


def normalize_post(platform, account, row):
    if platform == "douyin":
        user = row.get("author") or {}
        publisher = ident(user.get("sec_uid"))
        key = ident(row.get("aweme_id"))
        label = row.get("desc") or row.get("item_title")
    else:
        user = row.get("user") or {}
        publisher = ident(user.get("userid"))
        key = ident(row.get("id"))
        label = row.get("display_title") or row.get("title")
    if not key or account and publisher and publisher != account:
        raise ValueError("post identity")
    return Post(
        id=key,
        title=title(label, 200, "未提供标题"),
        url=post_url(platform, key, photo=row.get("aweme_type") == 68),
        published=timestamp(row.get("create_time")),
        author=title(user.get("nickname"), 100) or None,
        author_id=publisher,
        comments_status="partial",
        comments=[],
    )


def normalize_comment(platform, post, row):
    is_douyin = platform == "douyin"
    parent = row.get("aweme_id" if is_douyin else "note_id")
    if parent is not None and ident(parent) != post:
        raise ValueError("comment post identity")
    if row.get("hidden"):
        return None
    text = row.get("text" if is_douyin else "content")
    if text in ("", None):  # Image, sticker or otherwise no comment text.
        return None
    key = ident(row.get("cid" if is_douyin else "id"))
    if not key or not isinstance(text, str):
        raise ValueError("comment identity or text")
    user = row.get("user") or {}
    public_id = ident(user.get("sec_uid" if is_douyin else "userid"))
    profile = None
    profile_pattern = r"MS4w[A-Za-z0-9_-]{10,124}" if is_douyin else r"[0-9a-f]{24}"
    if public_id and re.fullmatch(profile_pattern, public_id):
        profile = profile_url(platform, public_id)
    return Comment(
        id=key,
        text=text[:2000],
        published=timestamp(row.get("create_time" if is_douyin else "time")),
        author=title(user.get("nickname"), 100, "未公开昵称"),
        author_id=public_id,
        profile=profile,
    )
