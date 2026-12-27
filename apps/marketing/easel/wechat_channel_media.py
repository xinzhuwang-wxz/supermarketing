"""Derive a WeChat channel edition from immutable approved media."""

from base64 import b64decode
from binascii import Error as Base64Error
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit


_INVALID = "渠道稿引用的素材与已审文件不一致。"
_HOSTS = {"mmbiz.qpic.cn", "mmbiz.qlogo.cn"}
_IMAGE_LABELS = {"封面": "cover", "所选素材原貌": "photo", "采用的取景区域": "detail"}
_OMISSIONS = {
    "audio": "渠道稿未附原音频，保留上方说明。",
    "video": "渠道稿未附原视频，保留上方说明。",
}


def _digest(source, kind):
    if not isinstance(source, str):
        raise ValueError(_INVALID)
    header, comma, encoded = source.partition(",")
    if not comma or not header.startswith("data:" + kind + "/") or not header.endswith(";base64"):
        raise ValueError(_INVALID)
    try:
        data = b64decode(encoded, validate=True)
    except (Base64Error, ValueError):
        raise ValueError(_INVALID) from None
    if not data:
        raise ValueError(_INVALID)
    return sha256(data).hexdigest(), header[5:-7]


def _media_url(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        raise ValueError("正文图片须使用微信 CDN 的 HTTPS 地址。")
    try:
        parsed = urlsplit(value)
    except ValueError:
        raise ValueError("正文图片须使用微信 CDN 的 HTTPS 地址。") from None
    if parsed.scheme != "https" or parsed.netloc.lower() not in _HOSTS or not parsed.path.startswith("/"):
        raise ValueError("正文图片须使用微信 CDN 的 HTTPS 地址。")
    return value


class _ChannelParser(HTMLParser):
    def __init__(self, files, media_urls=None, omit_av=False):
        super().__init__(convert_charrefs=False)
        self.files = files
        self.media_urls = media_urls
        self.omit_av = omit_av
        self.images = {}
        self.omissions = []
        self.cover = None
        self.ignored = None
        self.parts = []

    def _file(self, attrs, kind):
        digest, mime = _digest(attrs.get("src"), kind)
        matches = [f for f in self.files if f.get("sha256") == digest and f.get("mime") == mime]
        label = attrs.get("alt") or ""
        expected = _IMAGE_LABELS.get(label)
        if label.startswith("第 ") and label.endswith(" 张图卡"):
            expected = "card-" + label[2:-4]
        if expected:
            matches = [f for f in matches if f.get("key") == expected]
        if len(matches) != 1:
            raise ValueError(_INVALID)
        item = matches[0]
        if (not isinstance(item.get("key"), str) or not isinstance(item.get("name"), str)
                or ("content" in item and (
                    not isinstance(item["content"], bytes) or sha256(item["content"]).hexdigest() != digest
                ))):
            raise ValueError(_INVALID)
        return item

    def handle_starttag(self, tag, attrs):
        if self.ignored is not None:
            raise ValueError(_INVALID)
        if tag not in ("img", "audio", "video"):
            self.parts.append(self.get_starttag_text())
            return
        fields = dict(attrs)
        if len(fields) != len(attrs):
            raise ValueError(_INVALID)
        item = self._file(fields, "image" if tag == "img" else tag)
        if tag != "img":
            if self.media_urls is not None and not self.omit_av:
                raise ValueError("请明确确认渠道稿不附原音视频后再准备。")
            self.omissions.append(_OMISSIONS[tag])
            self.parts.append(f"<p>{_OMISSIONS[tag]}</p>")
            self.ignored = tag
        elif item["key"] == "cover":
            if self.cover is not None:
                raise ValueError(_INVALID)
            self.cover = item["sha256"]
        else:
            key = item["key"]
            self.images[key] = {field: item[field] for field in ("key", "name", "sha256")}
            if self.media_urls is not None:
                if key not in self.media_urls:
                    raise ValueError("请填写全部已审正文图片的渠道地址。")
                fields["src"] = _media_url(self.media_urls[key])
                self.parts.append("<img " + " ".join(
                    name if value is None else f'{name}="{escape(value, quote=True)}"'
                    for name, value in fields.items()
                ) + ">")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.ignored == tag:
            self.ignored = None

    def handle_endtag(self, tag):
        if self.ignored:
            if tag != self.ignored:
                raise ValueError(_INVALID)
            self.ignored = None
        elif tag not in ("audio", "video", "img"):
            self.parts.append(f"</{tag}>")
        else:
            raise ValueError(_INVALID)

    def handle_data(self, data):
        if self.ignored and data.strip():
            raise ValueError(_INVALID)
        if not self.ignored:
            self.parts.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")

    def handle_decl(self, decl):
        self.handle_data(f"<!{decl}>")

    def handle_comment(self, data):
        self.handle_data(f"<!--{data}-->")


def _parse(html, files, media_urls=None, omit_av=False):
    if not isinstance(html, bytes) or not isinstance(files, list) or any(
        not isinstance(file, dict) for file in files
    ):
        raise ValueError(_INVALID)
    parser = _ChannelParser(files, media_urls, omit_av)
    parser.feed(html.decode("utf-8"))
    parser.close()
    if parser.ignored or parser.cover is None:
        raise ValueError(_INVALID)
    return parser


def channel_assets(html: bytes, files: list) -> dict:
    parsed = _parse(html, files)
    return {"images": list(parsed.images.values()), "coverSha256": parsed.cover, "omissions": parsed.omissions}


def render_channel_html(html: bytes, files: list, media_urls: dict, omit_av: bool) -> str:
    if not isinstance(media_urls, dict) or type(omit_av) is not bool:
        raise ValueError(_INVALID)
    parsed = _parse(html, files, media_urls, omit_av)
    if parsed.images.keys() != media_urls.keys():
        raise ValueError("正文图片地址必须逐项对应已审素材。")
    return "".join(parsed.parts)
