"""Verify the original cover and reviewed CDN images before creating a draft."""

from hashlib import sha256
from io import BytesIO
import re
from urllib.parse import urlsplit

from PIL import Image
import requests


_COVER_URL = "https://api.weixin.qq.com/cgi-bin/material/get_material"
_CDN_HOSTS = {"mmbiz.qpic.cn", "mmbiz.qlogo.cn"}
_MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,512}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_BYTES = 16 * 1024 * 1024
_MAX_PIXELS = 16_000_000
_FORMATS = {"PNG", "JPEG", "WEBP", "GIF", "BMP"}
_INVALID = "原公众号稿件的素材校验信息有误。"
_MISMATCH = "公众号素材无法按已审文件摘要核验。"


class MediaVerificationError(ValueError):
    """A safely identifiable component of the original proof did not verify."""

    def __init__(self, component, image_index=None):
        super().__init__(_MISMATCH)
        self.component = component
        self.image_index = image_index


def _image_url(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 4096
            or any(char.isspace() or ord(char) < 32 or char == "\\" for char in value)):
        raise ValueError(_INVALID)
    try:
        parsed = urlsplit(value)
    except ValueError:
        raise ValueError(_INVALID) from None
    if parsed.scheme != "https" or parsed.netloc.lower() not in _CDN_HOSTS or not parsed.path or parsed.fragment:
        raise ValueError(_INVALID)
    return parsed._replace(netloc=parsed.netloc.lower()).geturl()


def _read_bytes(method, url, **kwargs):
    # A fresh session avoids .netrc credentials or inherited proxy configuration.
    with requests.Session() as session:
        session.trust_env = False
        with session.request(method, url, stream=True, allow_redirects=False, timeout=(4, 10), **kwargs) as reply:
            if reply.status_code != 200:
                raise ValueError(_MISMATCH)
            data = bytearray()
            for chunk in reply.iter_content(chunk_size=65536):
                data.extend(chunk)
                if len(data) > _MAX_BYTES:
                    raise ValueError(_MISMATCH)
            return bytes(data)


def _read_cover(token, media_id):
    return _read_bytes("POST", _COVER_URL, params={"access_token": token}, json={"media_id": media_id})


def _read_image(url):
    return _read_bytes("GET", _image_url(url))


def _match(data, digest):
    if not isinstance(data, bytes) or not 0 < len(data) <= _MAX_BYTES or sha256(data).hexdigest() != digest:
        raise ValueError(_MISMATCH)
    with Image.open(BytesIO(data)) as image:
        if image.format not in _FORMATS or not 0 < image.width * image.height <= _MAX_PIXELS:
            raise ValueError(_MISMATCH)
        image.verify()
    with Image.open(BytesIO(data)) as image:
        image.load()


def _check_digest(value):
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ValueError(_INVALID)
    return value


class WeChatMediaVerifier:
    def __init__(self, *, read_cover=_read_cover, read_image=_read_image):
        self.read_cover = read_cover
        self.read_image = read_image

    def __call__(self, token, proof):
        if (not isinstance(token, str) or not 1 <= len(token) <= 2048
                or any(char.isspace() or ord(char) < 32 for char in token)
                or not isinstance(proof, dict) or set(proof) != {"cover", "images"}):
            raise ValueError(_INVALID)
        cover = proof["cover"]
        images = proof["images"]
        if (not isinstance(cover, dict) or set(cover) != {"id", "sha256"}
                or not isinstance(cover["id"], str) or not _MEDIA_ID.fullmatch(cover["id"])
                or not isinstance(images, list) or len(images) > 30):
            raise ValueError(_INVALID)
        cover_digest = _check_digest(cover["sha256"])
        by_url = {}
        for index, item in enumerate(images, 1):
            if not isinstance(item, dict) or set(item) != {"url", "sha256"}:
                raise ValueError(_INVALID)
            url = _image_url(item["url"])
            digest = _check_digest(item["sha256"])
            if by_url.setdefault(url, (digest, index))[0] != digest:
                raise ValueError(_INVALID)
        try:
            _match(self.read_cover(token, cover["id"]), cover_digest)
        except Exception:
            raise MediaVerificationError("cover") from None
        for url, (digest, index) in by_url.items():
            try:
                _match(self.read_image(url), digest)
            except Exception:
                raise MediaVerificationError("image", index) from None
