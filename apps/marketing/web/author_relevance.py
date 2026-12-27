"""Explainable merchant relevance for both the editor and unattended trend drafting."""

from __future__ import annotations

import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator

from easel.trends.protocol import CollectorError, web_url


AUTO_STARS = 4
# Common connective and ranking language does not establish a merchant relationship.
_GENERIC = frozenset(
    "我们 今天 最新 发布 热搜 热门 突然 关注 中国 全国 今年 已经 关于 一个 可以 适合 "
    "支持 使用 提供 相关 活动 官方 这个 这些 以及 进行 现在 用户 服务 公司 产品 品牌 "
    "生活 体验 商品 真的 你的 自己 通过 推荐 如何 发现 大家 内容 消息 记者 看到 "
    "the for and with this from".split()
)


class Trend(BaseModel):
    """Only source observations are accepted. The server always computes eligibility."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")
    id: str = Field(max_length=512)
    platform: str = Field(max_length=160)
    title: str = Field(min_length=1, max_length=1000)
    hot: str = Field(default="", max_length=256)
    url: str = Field(default="", max_length=8192)
    published_at: str | None = Field(default=None, max_length=64)
    stale: bool = False
    detail: str = Field(default="", max_length=4000)

    @field_validator("url")
    @classmethod
    def public_link(cls, value):
        try:
            return web_url(value, optional=True)
        except CollectorError:
            return ""


class MatchQuery(BaseModel):
    items: list[Trend] = Field(max_length=500)
    keywords: str | None = Field(default=None, max_length=300)


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def topic_key(title: str) -> str:
    """Treat typographic variants of one headline as the same editorial topic."""
    return "".join(ch for ch in _normalize(title) if ch.isalnum())


def keywords(value):
    return list(
        dict.fromkeys(
            word for word in re.split(r"[,，、;；\s]+", _normalize(value)) if word
        )
    )


def _fragments(text):
    """Use whole Latin words and adjacent Han characters without a tokenizer dependency."""
    for word in re.findall(r"[a-z][a-z0-9]*|[一-鿿]+", _normalize(text)):
        if len(word) < 2 or word in _GENERIC:
            continue
        if word.isascii():
            yield word
        else:
            for size in range(min(len(word), 6), 1, -1):
                for i in range(len(word) - size + 1):
                    part = word[i : i + size]
                    if part not in _GENERIC:
                        yield part


def _distinct(matches):
    """A keyword and its substrings are one reason, not several independent signals."""
    selected = []
    for value in sorted(matches, key=lambda t: (-len(t), t)):
        if not any(value in other for other in selected):
            selected.append(value)
        if len(selected) >= 3:
            break
    return selected


class MerchantMatcher:
    def __init__(self, profile, override=None):
        self.words = [
            word
            for word in keywords(profile.keywords if override is None else override)
            if len(topic_key(word)) >= 2 and word not in _GENERIC
        ]
        self.facts = set(_fragments(profile.facts))
        self.products = set(_fragments(profile.product))

    def score(self, item: Trend, *, duplicate=False):
        title = _normalize(item.title)
        terms = set(_fragments(title))
        matched = _distinct(
            word
            for word in self.words
            if (word in terms if word.isascii() and word.isalnum() else word in title)
        )
        facts = _distinct(self.facts & terms)
        products = _distinct(self.products & terms)
        business = _distinct(facts + products)
        reasons = []
        for name, values in (
            ("关键词", matched),
            ("店铺资料", facts),
            ("商品资料", products),
        ):
            if values:
                reasons.append(f"{name}匹配「{'、'.join(values)}」")
        if matched and facts and products:
            stars = 5
        elif (
            (matched and business)
            or len(matched) >= 2
            or (facts and products and len(business) >= 2)
        ):
            stars = 4
        elif matched or (business and len(business[0]) >= 3):
            stars = 3
        elif business:
            stars = 2
        else:
            stars = 1
            reasons.append("未发现与账号关键词、店铺或商品相关的标题线索")
        if item.stale:
            reasons.append("缓存榜单仅供手动参考")
        if duplicate:
            reasons.append("本账号已处理过该热点，可手动再次创作")
        if stars < AUTO_STARS:
            reasons.append("未达到自动创作所需的四星")
        return {
            **item.model_dump(),
            "detail": item.detail
            or ("请打开来源查看详情" if item.url else "数据源仅提供标题"),
            "stars": stars,
            "reasons": reasons,
            "duplicate": duplicate,
            "eligible": stars >= AUTO_STARS and not duplicate and not item.stale,
        }
