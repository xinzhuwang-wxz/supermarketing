"""Normalized social work and comment records."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Status = Literal["ready", "partial", "blocked", "failure"]
PLATFORMS = {
    "xiaohongshu": ("xiaohongshu.com", "user/profile", "explore"),
    "douyin": ("douyin.com", "user", "video"),
}


def profile_url(platform, account):
    host, path, _ = PLATFORMS[platform]
    return f"https://www.{host}/{path}/{account}"


def post_url(platform, post_id, *, photo=False):
    host, _, path = PLATFORMS[platform]
    if platform == "douyin" and photo:
        path = "note"
    return f"https://www.{host}/{path}/{post_id}"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Comment(Record):
    id: ID
    text: str = Field(min_length=1, max_length=2000)
    published: AwareDatetime | None
    author: str = Field(default="未公开昵称", max_length=100)
    author_id: ID | None = None
    profile: str | None = Field(default=None, max_length=500)


class Post(Record):
    id: ID
    title: str = Field(max_length=200)
    url: str | None = Field(default=None, max_length=600)
    published: AwareDatetime | None
    author: str | None = Field(default=None, max_length=100)
    author_id: ID | None = None
    comments_status: Status
    comments: list[Comment] = Field(max_length=500)


class CollectionUnavailable(Exception):
    def __init__(self, status: Status, message: str):
        self.status = status
        super().__init__(message)
