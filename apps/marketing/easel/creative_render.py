"""Readable, self-contained creative files assembled from adopted run and interview inputs."""

from base64 import b64encode
from html import escape
from io import BytesIO
import re
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFont, ImageOps

FONT = (
    Path(__file__).resolve().parents[1]
    / "skills/builtin/video-production/vendor/video-pipeline-sdk/assets/fonts/MaShanZheng-Regular.ttf"
)


def validate_cover(content):
    if not content or len(content) > 16 * 1024 * 1024:
        raise HTTPException(422, "请提供不超过 16 MiB 的非空 PNG 封面")
    try:
        with Image.open(BytesIO(content)) as im:
            if im.format != "PNG" or im.width * im.height > 24000000:
                raise ValueError
            im.load()
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "封面必须是可完整解码的 PNG") from error


def readable(text):
    # The 14-owned raw Markdown remains archived; the printed page uses text emphasis without delimiters.
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"([0-9])\ufe0f?\u20e3", r"\1.", text)
    return text


CLOSING_PUNCTUATION = "，。！？、；：）》】〕］’”…,.!?;:)]}"


def wrap(text, font, width):
    lines = []
    for paragraph in readable(text).splitlines():
        line = ""
        for char in paragraph:
            if line and font.getlength(line + char) > width:
                if char in CLOSING_PUNCTUATION:
                    text_before_punctuation = line.rstrip(CLOSING_PUNCTUATION)
                    break_at = len(text_before_punctuation) - 1
                    tail = line[break_at:] + char
                    if break_at > 0 and font.getlength(tail) <= width:
                        lines.append(line[:break_at])
                        line = tail
                        continue
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    return lines


def photographs(content, region=None):
    """Keep photographic detail and the chosen source region in portable JPEGs."""
    try:
        with Image.open(BytesIO(content)) as image:
            if image.width * image.height > 40_000_000:
                raise ValueError
            source = ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "选定原件不能解码为作品配图") from error
    images = {"photo": source}
    if region and tuple(region) != (0, 0, 1, 1):
        x0, y0, x1, y1 = region
        box = (
            int(x0 * source.width),
            int(y0 * source.height),
            min(source.width, max(1, round(x1 * source.width))),
            min(source.height, max(1, round(y1 * source.height))),
        )
        if box[2] > box[0] and box[3] > box[1]:
            images["detail"] = source.crop(box)
    files = {}
    for key, image in images.items():
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        out = BytesIO()
        image.save(out, "JPEG", quality=88, optimize=True)
        files[key] = (key + ".jpg", "image/jpeg", out.getvalue())
    return files


def cards(title, sections, photographs=(), *, positions=None):
    heading = ImageFont.truetype(str(FONT), 38)
    body = ImageFont.truetype(str(FONT), 36)
    result = []
    samples = []
    for source in photographs:
        with Image.open(BytesIO(source)) as photo:
            samples.append(
                ImageOps.contain(
                    photo.convert("RGB"), (692, 375), Image.Resampling.LANCZOS
                )
            )
    for section_index, section in enumerate(sections):
        lines = wrap(section, body, 692)
        # Each image is independent and preserves the entire paragraph across continuation cards.
        page_lines = 8 if samples else 14
        for start in range(0, len(lines), page_lines):
            im = Image.new("RGB", (800, 960), "#f7f4eb")
            draw = ImageDraw.Draw(im)
            draw.rectangle((0, 0, 800, 17), fill="#304b63")
            head = wrap(title, heading, 692)
            if len(head) > 2:
                head = head[:2]
                head[-1] = head[-1][:-1] + "…"
            draw.multiline_text(
                (54, 45), "\n".join(head), font=heading, fill="#253747", spacing=4
            )
            if samples:
                picture = samples[section_index % len(samples)]
                im.paste(
                    picture,
                    ((800 - picture.width) // 2, 150 + (375 - picture.height) // 2),
                )
            draw.multiline_text(
                (54, 550 if samples else 170),
                "\n".join(lines[start : start + page_lines]),
                font=body,
                fill="#162734",
                spacing=6 if samples else 13,
            )
            draw.text((54, 885), str(len(result) + 1), font=heading, fill="#566c7a")
            out = BytesIO()
            im.save(out, "PNG")
            result.append(out.getvalue())
            if positions is not None:
                positions["card-" + str(len(result))] = section_index + 1
    return result


def render(
    title, fmt, sections, cover, *, retained=None, media=None, credit="", transcripts=(), positions=None
):
    validate_cover(cover)
    files = {"cover": ("cover.png", "image/png", cover)}
    media = media or {}
    files.update(media)
    appendices = []
    if "photo" in media:
        appendices.append("![所选素材原貌](photo.jpg)")
    if "detail" in media:
        appendices.append("![取景区域](detail.jpg)")
    clips = [f for k, f in media.items() if k.startswith("audio-")]
    article = "\n".join(sections)
    audio_labels = []
    for i, (name, _, _) in enumerate(clips, 1):
        quote = transcripts[i - 1] if i <= len(transcripts) else ""
        label = f"音频节选 {i}"
        if quote and quote not in article:
            label += " · “" + quote + "”"
        audio_labels.append(label)
        appendices.append(f"[{label}]({name})")
    movies = [v for k, v in media.items() if k.startswith("video-")]
    appendices.extend(
        f"[实拍视频节选 {i}]({name})" for i, (name, _, _) in enumerate(movies, 1)
    )
    if credit:
        appendices.append(credit)
    body = (
        "# " + title + "\n\n" + "\n\n".join([*sections, *appendices]) + "\n"
    ).encode()
    files["body"] = retained["body"] if retained else ("body.md", "text/markdown", body)

    def img(data, label):
        return f'<img alt="{escape(label, quote=True)}" src="data:image/png;base64,{b64encode(data).decode()}">'

    parts = [f"<h1>{escape(title)}</h1>", img(cover, "封面")]
    if fmt == "cards":
        images = (
            [data for key, (_, _, data) in retained.items() if key.startswith("card-")]
            if retained is not None
            else cards(
                title,
                sections,
                [media[k][2] for k in ("photo", "detail") if k in media],
                positions=positions,
            )
        )
        for i, data in enumerate(images, 1):
            files["card-" + str(i)] = (f"card-{i}.png", "image/png", data)
            parts.append(img(data, f"第 {i} 张图卡"))
    else:
        parts.extend(
            "<p>" + escape(readable(text)).replace("\n", "<br>") + "</p>"
            for text in sections
        )
    for key, alt in (("photo", "所选素材原貌"), ("detail", "采用的取景区域")):
        if key in media:
            data = b64encode(media[key][2]).decode()
            figure = f'<figure><img alt="{alt}" src="data:image/jpeg;base64,{data}"><figcaption>{alt}</figcaption></figure>'
            if fmt == "article":
                parts.insert(min(3 if key == "photo" else 6, len(parts)), figure)
    if credit:
        parts.append("<p>" + escape(credit) + "</p>")
    for i, (_, mime, content) in enumerate(clips, 1):
        parts.append(
            f'<figure><figcaption>{escape(audio_labels[i - 1])}</figcaption><audio controls preload="metadata" src="data:{mime};base64,{b64encode(content).decode()}"></audio></figure>'
        )
    for i, (_, mime, content) in enumerate(movies, 1):
        parts.append(
            f'<figure><figcaption>实拍视频节选 {i}</figcaption><video controls playsinline preload="metadata" style="max-width:100%;max-height:65vh" src="data:{mime};base64,{b64encode(content).decode()}"></video></figure>'
        )
    html = (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'
        + escape(title)
        + "</title><style>body{max-width:48rem;margin:2rem auto;padding:0 1rem;line-height:1.8;font-family:system-ui,sans-serif}img{max-width:100%;display:block;margin:1rem auto}h1{line-height:1.3}</style><main>"
        + "".join(parts)
        + "</main></html>"
    )
    files["preview"] = ("preview.html", "text/html", html.encode())
    return files
