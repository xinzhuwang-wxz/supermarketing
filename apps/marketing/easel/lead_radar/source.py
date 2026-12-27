"""Normalized account-scoped data shared by radar sources."""

import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlencode, urlsplit

from pydantic import AwareDatetime, Field

from easel.collection.types import (
    ID,
    PLATFORMS,
    Post,
    Record,
    Status,
    post_url as post_url,
    profile_url as profile_url,
    CollectionUnavailable as SnapshotUnavailable,
)

Channel = Literal["snapshot", "public", "login", "justoneapi"]


def profile_identity(value):
    url = urlsplit(value.strip())
    for platform, (host, prefix, _) in PLATFORMS.items():
        if url.scheme == "https" and url.netloc.lower() in (host, "www." + host):
            match = re.fullmatch("/" + prefix + r"/([A-Za-z0-9_-]{1,128})/?", url.path)
            if match:
                return platform, match[1]
    raise ValueError("请输入小红书或抖音的 HTTPS 账号主页，不支持作品或短链接")


def post_identity(value):
    url = urlsplit(value.strip())
    for platform, (host, _, path) in PLATFORMS.items():
        paths = (path, "note") if platform == "douyin" else (path, "discovery/item")
        pattern = "|".join(paths)
        key = r"[0-9]{10,24}" if platform == "douyin" else r"[0-9a-f]{24}"
        if url.scheme == "https" and url.netloc.lower() in (host, "www." + host):
            match = re.fullmatch(rf"/({pattern})/({key})/?", url.path)
            if match:
                canonical = post_url(platform, match[2], photo=match[1] == "note")
                if platform == "xiaohongshu":
                    canonical = share_link(canonical, url.query)
                return platform, canonical, match[2]
    raise ValueError("请填写小红书笔记或抖音作品的完整 HTTPS 链接")


def share_link(canonical, query):
    params = parse_qs(query)
    tokens = params.get("xsec_token", [])
    sources = params.get("xsec_source", [])
    if len(tokens) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{1,400}={0,2}", tokens[0]):
        return canonical
    fields = {"xsec_token": tokens[0]}
    if len(sources) == 1 and re.fullmatch(r"[a-zA-Z0-9_]{1,40}", sources[0]):
        fields["xsec_source"] = sources[0]
    return canonical + "?" + urlencode(fields)


def monitored_link(value):
    platform, account = profile_identity(value)
    canonical = profile_url(platform, account)
    if platform == "xiaohongshu":
        canonical = share_link(canonical, urlsplit(value.strip()).query)
    return (platform, account), canonical


def live_identity(platform, account):
    pattern = (
        r"[0-9a-f]{24}" if platform == "xiaohongshu" else r"MS4w[A-Za-z0-9_-]{10,124}"
    )
    if not re.fullmatch(pattern, account):
        raise SnapshotUnavailable(
            "blocked", "实时采集需要平台完整的账号主页链接；当前主页 ID 格式不适用"
        )


class Snapshot(Record):
    platform: Literal["xiaohongshu", "douyin"]
    account: ID
    source: Literal["synthetic", "authorized_public"]
    captured: AwareDatetime
    discovery_status: Status
    posts: list[Post] = Field(max_length=100)
    channel: Channel = "snapshot"
    detail: str = Field(default="", max_length=500)


class SnapshotSource:
    """The operator's provider atomically replaces a rolling-window snapshot."""

    def __init__(self, directory: Path | None):
        self.directory = directory

    def exists(self, platform, account):
        return self.directory is not None and os.path.lexists(
            self.directory / f"{platform}-{account}.json"
        )

    def read(self, platform, account, now):
        if not self.directory:
            raise SnapshotUnavailable("blocked", "尚未配置授权快照来源；未访问平台")
        path = self.directory / f"{platform}-{account}.json"
        try:
            if path.is_symlink() or not path.is_file():
                raise SnapshotUnavailable("blocked", "此账号没有授权快照；未访问平台")
            with open(
                path,
                "rb",
                opener=lambda p, f: os.open(p, f | getattr(os, "O_NOFOLLOW", 0)),
            ) as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("size")
            snapshot = Snapshot.model_validate_json(raw)
            if (snapshot.platform, snapshot.account) != (
                platform,
                account,
            ) or snapshot.captured > now:
                raise ValueError("identity or time")
            return snapshot.model_copy(update={"channel": "snapshot", "detail": ""})
        except (OSError, ValueError) as error:
            raise SnapshotUnavailable(
                "failure", "快照不可读、格式错误或账号/时间不符；请检查来源后重试"
            ) from error
