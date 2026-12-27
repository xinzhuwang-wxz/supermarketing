"""Create one reviewed draft using the original WeChat account's scoped grant."""

from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
import requests
import yaml

from .wechat_draft_reader import (
    WeChatDraftReader, _MEDIA_ID, _OPTIONAL_FIELDS, _REQUIRED_FIELDS, _RESPONSE_LIMIT,
    _STABLE_TOKEN, _result,
    draft_content_digest,
)
from .wechat_media_verifier import MediaVerificationError


_DRAFT_ADD = "/cgi-bin/draft/add"
_NOT_SENT = "公众号草稿提交已停止。"
_UNKNOWN = "公众号草稿提交结果待核查。"
_UNSUPPORTED_MEDIA = "已审文章含无法直接提交的内嵌媒体。"
_MEDIA_HOSTS = {"mmbiz.qpic.cn", "mmbiz.qlogo.cn"}
_UNSUPPORTED_TAGS = {"base", "embed", "iframe", "link", "math", "meta", "object", "script", "svg"}
_MEDIA_ATTRIBUTES = {"background", "data-original", "data-src", "dynsrc", "lowsrc", "poster", "src"}
_UNSUPPORTED_ATTRIBUTES = {"data-srcset", "imagesrcset", "manifest", "srcdoc", "srcset", "xlink:href"}
_CSS_RESOURCE = re.compile(
    r"\\|/\*|@|\b(?:url|src|image|(?:-webkit-)?image-set|cross-fade|element)\s*\(",
    re.IGNORECASE,
)


class DraftNotSent(ValueError):
    """Preflight stopped the request or WeChat explicitly rejected its credentials."""


class DraftOutcomeUnknown(ValueError):
    """A draft request may have reached WeChat without a usable receipt."""


class DraftMediaNotSent(DraftNotSent):
    def __init__(self, component, image_index=None):
        super().__init__("原公众号封面或正文图片无法按已审素材核对，创建未发出。")
        self.component = component
        self.image_index = image_index


def _check_media_url(value):
    if not value or "\\" in value or any(char.isspace() or ord(char) < 32 for char in value):
        raise DraftNotSent(_UNSUPPORTED_MEDIA)
    url = urlsplit(value)
    if url.scheme != "https" or url.netloc.lower() not in _MEDIA_HOSTS or not url.path.startswith("/"):
        raise DraftNotSent(_UNSUPPORTED_MEDIA)


class _DraftMediaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_style = False
        self.media_urls = set()

    def handle_starttag(self, tag, attrs):
        if tag in _UNSUPPORTED_TAGS:
            if tag == "meta":
                names = {name for name, _ in attrs}
                if names == {"charset"} or (
                    names == {"name", "content"} and len(attrs) == 2
                    and dict(attrs)["name"] == "viewport"
                ):
                    return
            raise DraftNotSent(_UNSUPPORTED_MEDIA)
        if tag == "style":
            self.in_style = True
        for name, value in attrs:
            if name in _UNSUPPORTED_ATTRIBUTES or name.startswith("on"):
                raise DraftNotSent(_UNSUPPORTED_MEDIA)
            if name in _MEDIA_ATTRIBUTES:
                _check_media_url(value)
                self.media_urls.add(value)
            if name == "href":
                if tag not in {"a", "area"} or not value or (
                    not value.startswith("#") and urlsplit(value).scheme not in {"http", "https", "mailto"}
                ):
                    raise DraftNotSent(_UNSUPPORTED_MEDIA)
            if name == "style" and _CSS_RESOURCE.search(value or ""):
                raise DraftNotSent(_UNSUPPORTED_MEDIA)

    def handle_startendtag(self, tag, attrs):
        if tag == "style":
            raise DraftNotSent(_UNSUPPORTED_MEDIA)
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    def handle_data(self, data):
        if self.in_style and _CSS_RESOURCE.search(data):
            raise DraftNotSent(_UNSUPPORTED_MEDIA)


def validate_draft_media(payload):
    """Check the approved HTML and cover IDs without modifying the payload."""
    try:
        if not isinstance(payload, dict) or set(payload) != {"articles"}:
            raise ValueError
        draft_content_digest(payload["articles"])
        media_urls = set()
        for article in payload["articles"]:
            if set(article).difference((*_REQUIRED_FIELDS, *_OPTIONAL_FIELDS)):
                raise ValueError
            if not _MEDIA_ID.fullmatch(article["thumb_media_id"]):
                raise DraftNotSent(_UNSUPPORTED_MEDIA)
            parser = _DraftMediaParser()
            parser.feed(article["content"])
            parser.close()
            if parser.in_style:
                raise DraftNotSent(_UNSUPPORTED_MEDIA)
            media_urls.update(parser.media_urls)
        return media_urls
    except DraftNotSent:
        raise
    except (TypeError, ValueError):
        raise DraftNotSent(_UNSUPPORTED_MEDIA) from None


def _request_json(path, payload, *, token=None):
    if path not in (_STABLE_TOKEN, _DRAFT_ADD):
        raise ValueError
    with requests.post(
        "https://api.weixin.qq.com" + path,
        params={"access_token": token} if token is not None else None,
        json=payload, allow_redirects=False, stream=True, timeout=(4, 10),
    ) as response:
        if response.status_code != 200:
            raise ValueError
        data = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            data.extend(chunk)
            if len(data) > _RESPONSE_LIMIT:
                raise ValueError
        return json.loads(data)


class WeChatDraftWriter:
    def __init__(self, directory, *, request_json=_request_json, media_verifier=None):
        self.directory = directory
        self.reader = WeChatDraftReader(directory)
        self.request_json = request_json
        self.media_verifier = media_verifier

    def _scope(self, descriptor):
        binding, app_id = self.directory.wechat_draft_preparation_scope(
            descriptor["accountId"], descriptor["generation"], action="draft_create",
        )
        if (binding.subject, app_id) != (descriptor["subject"], descriptor["wechatAppId"]):
            raise ValueError
        return binding, self.reader._scoped_secret(descriptor)

    def _preflight(self, descriptor, payload, media_proof):
        urls = validate_draft_media(payload)
        if self.media_verifier is not None:
            try:
                if (len(payload["articles"]) != 1
                    or media_proof["cover"]["id"] != payload["articles"][0]["thumb_media_id"]
                    or {item["url"] for item in media_proof["images"]} != urls):
                    raise ValueError
            except (KeyError, ValueError, TypeError):
                raise DraftMediaNotSent("scope") from None
        try:
            if (
                descriptor.get("platform") != "wechat-oa" or descriptor.get("mode") != "live"
                or descriptor.get("action") != "draft"
                or draft_content_digest(payload["articles"]) != descriptor["draftContentSha256"]
            ):
                raise ValueError
            binding, secret = self._scope(descriptor)
            token = _result(self.request_json(_STABLE_TOKEN, {
                "grant_type": "client_credential", "appid": descriptor["wechatAppId"],
                "secret": secret, "force_refresh": False,
            })).get("access_token")
            if (not isinstance(token, str) or not 1 <= len(token) <= 2048
                    or any(char.isspace() or ord(char) < 32 for char in token)
                    or self._scope(descriptor) != (binding, secret)):
                raise ValueError
        except (HTTPException, AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError,
                yaml.YAMLError, requests.RequestException):
            raise DraftNotSent(_NOT_SENT) from None

        if self.media_verifier is not None:
            try:
                self.media_verifier(token, media_proof)
                if self._scope(descriptor) != (binding, secret):
                    raise ValueError
            except MediaVerificationError as error:
                raise DraftMediaNotSent(error.component, error.image_index) from None
            except (HTTPException, OSError, RuntimeError, ValueError):
                raise DraftMediaNotSent("scope") from None
        return token

    def check_media(self, descriptor, payload, media_proof):
        """Run the same read checks without claiming or submitting the operation."""
        if self.media_verifier is None:
            raise DraftMediaNotSent("scope")
        self._preflight(descriptor, payload, media_proof)

    def __call__(self, descriptor, payload, before_submit, *, media_proof=None):
        token = self._preflight(descriptor, payload, media_proof)
        before_submit()
        try:
            reply = self.request_json(_DRAFT_ADD, payload, token=token)
        except Exception:
            raise DraftOutcomeUnknown(_UNKNOWN) from None
        if not isinstance(reply, dict):
            raise DraftOutcomeUnknown(_UNKNOWN)
        code = reply.get("errcode", 0)
        # Only a recognized credential rejection establishes that draft creation did not run.
        if type(code) is int and code == 40001 and "media_id" not in reply:
            raise DraftNotSent(_NOT_SENT)
        media_id = reply.get("media_id")
        if type(code) is not int or code != 0 or not isinstance(media_id, str) or not _MEDIA_ID.fullmatch(media_id):
            raise DraftOutcomeUnknown(_UNKNOWN)
        return media_id
