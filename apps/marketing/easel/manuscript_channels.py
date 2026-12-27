"""Supported studio channels and their default draft formats. No dispatch authority."""

from typing import Literal

Channel = Literal[
    "wechat-oa", "xiaohongshu", "douyin", "kuaishou", "weixin-channels",
    "bilibili", "zhihu", "juejin", "toutiao", "twitter-x",
]

CHANNEL_FORMATS: dict[Channel, tuple[str, ...]] = {
    "wechat-oa": ("article", "video"),
    "xiaohongshu": ("image", "text"),
    "douyin": ("image", "text"),
    "kuaishou": ("image", "video"),
    "weixin-channels": ("video",),
    "bilibili": ("video",),
    "zhihu": ("article",),
    "juejin": ("article",),
    "toutiao": ("article",),
    "twitter-x": ("text",),
}
DEFAULT_FORMAT = {channel: formats[0] for channel, formats in CHANNEL_FORMATS.items()}

# Older clients also saved scripts and other historical formats on these channels.
LEGACY_CHANNELS = frozenset({"wechat-oa", "xiaohongshu", "douyin"})


def initial_format(platform: Channel) -> str:
    """A text-only idea or workflow input starts without any media."""
    return "text" if "text" in CHANNEL_FORMATS[platform] else DEFAULT_FORMAT[platform]
