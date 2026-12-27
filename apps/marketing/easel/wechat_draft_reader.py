"""Read one original WeChat draft using independently authorized, scoped credentials."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import re

from fastapi import HTTPException
import requests
import yaml

from .effect_recovery import canonical


_STABLE_TOKEN = "/cgi-bin/stable_token"
_DRAFT_GET = "/cgi-bin/draft/get"
_RESPONSE_LIMIT = 4 * 1024 * 1024
_READ_FAILED = "公众号原草稿读取失败，保留原操作待核查。"
_MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,512}")
_REQUIRED_FIELDS = ("title", "content", "thumb_media_id")
_OPTIONAL_FIELDS = ("author", "digest", "content_source_url")


def _request_json(path, payload, *, token=None):
    if path not in (_STABLE_TOKEN, _DRAFT_GET):
        raise ValueError(_READ_FAILED)
    with requests.post(
        "https://api.weixin.qq.com" + path,
        params={"access_token": token} if token else None,
        json=payload, allow_redirects=False, stream=True, timeout=(4, 10),
    ) as response:
        if response.status_code != 200:
            raise ValueError(_READ_FAILED)
        data = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            data.extend(chunk)
            if len(data) > _RESPONSE_LIMIT:
                raise ValueError(_READ_FAILED)
        return json.loads(data)


def _result(reply):
    if not isinstance(reply, dict):
        raise ValueError(_READ_FAILED)
    code = reply.get("errcode", 0)
    if type(code) is not int or code != 0:
        raise ValueError(_READ_FAILED)
    return reply


def draft_content_digest(items):
    """Hash the ordered article fields shared by the approved payload and readback."""
    if not isinstance(items, list) or not 1 <= len(items) <= 8:
        raise ValueError(_READ_FAILED)
    projected = []
    for item in items:
        if (not isinstance(item, dict)
                or any(not isinstance(item.get(key), str) or not item[key].strip()
                       for key in _REQUIRED_FIELDS)
                or any(not isinstance(item.get(key, ""), str) for key in _OPTIONAL_FIELDS)):
            raise ValueError(_READ_FAILED)
        projected.append({key: item.get(key, "") for key in (*_REQUIRED_FIELDS, *_OPTIONAL_FIELDS)})
    return sha256(canonical(projected).encode()).hexdigest()


class WeChatDraftReader:
    def __init__(self, directory, *, request_json=_request_json):
        self.directory = directory
        self.request_json = request_json

    def _scoped_secret(self, descriptor):
        app_id = descriptor["wechatAppId"]
        binding = self.directory.wechat_draft_read_scope(
            descriptor["accountId"], descriptor["generation"], descriptor["subject"], app_id,
        )
        path = binding.directory / "wechat-publisher.yaml"
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError(_READ_FAILED)
        prepared = yaml.safe_load(path.read_text(encoding="utf-8"))
        account = prepared["accounts"]["web"]
        secret = account.get("app_secret")
        if account.get("app_id") != app_id or not isinstance(secret, str) or not secret.strip():
            raise ValueError(_READ_FAILED)
        return secret

    def __call__(self, descriptor, media_id):
        try:
            return self._read(descriptor, media_id)
        except (HTTPException, AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError,
                yaml.YAMLError, requests.RequestException):
            raise ValueError(_READ_FAILED) from None

    def _read(self, descriptor, media_id):
        if (
            descriptor.get("platform") != "wechat-oa" or descriptor.get("mode") != "live"
            or descriptor.get("action") != "draft" or not isinstance(media_id, str)
            or not _MEDIA_ID.fullmatch(media_id)
        ):
            raise ValueError(_READ_FAILED)
        secret = self._scoped_secret(descriptor)
        token = _result(self.request_json(_STABLE_TOKEN, {
            "grant_type": "client_credential", "appid": descriptor["wechatAppId"],
            "secret": secret, "force_refresh": False,
        })).get("access_token")
        if (not isinstance(token, str) or not 1 <= len(token) <= 2048
                or any(char.isspace() or ord(char) < 32 for char in token)
                or self._scoped_secret(descriptor) != secret):
            raise ValueError(_READ_FAILED)
        reply = _result(self.request_json(_DRAFT_GET, {"media_id": media_id}, token=token))
        if reply.get("media_id", media_id) != media_id or self._scoped_secret(descriptor) != secret:
            raise ValueError(_READ_FAILED)
        return {
            "mediaId": media_id,
            "subject": descriptor["subject"],
            "bindingGeneration": descriptor["generation"],
            "contentSha256": draft_content_digest(reply.get("news_item")),
            "observedAt": datetime.now(timezone.utc).isoformat(),
        }
