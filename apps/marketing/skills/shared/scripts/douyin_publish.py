#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Offline Douyin handoff for SuperMarketing. No platform or account access."""
import argparse
import json
from pathlib import Path
import sys

MANUAL = "此版本支持抖音本地预演与人工交接。请在创作者平台手动操作，核对后回填结果。"


def parser():
    cli = argparse.ArgumentParser(description=MANUAL)
    cli.add_argument("command", choices=["plan", "check", "selftest", "publish", "publish-video",
                                        "read-work", "whoami", "login"])
    for name in ("title", "content", "images", "video", "tags", "expected-subject", "work-id",
                 "profile-base", "proxy", "qr-out", "status-file", "timeout", "sms-code-file"):
        cli.add_argument("--" + name)
    for name in ("exec", "fictional", "rehearsal-report", "handoff", "headed", "allow-unsafe",
                 "keep-open", "no-proxy"):
        cli.add_argument("--" + name, action="store_true")
    return cli


def describe(a):
    if a.exec or a.command in {"login", "whoami", "read-work"}:
        return {"error": MANUAL, "notSubmitted": True, "loggedIn": False}
    if a.command in {"selftest", "check"}:
        return {"manual": True, "online": False, "message": MANUAL}
    if a.command == "plan" and not (a.images or a.video):
        return {"manual": True, "steps": ["本地预览文案与素材", "人工核对目标账号", "人工提交并查回原作品"]}
    if (a.fictional or a.handoff) and not a.rehearsal_report:
        raise ValueError("请同时选择 --rehearsal-report 保存预演结果。")
    if not a.title or not a.title.strip() or len(a.title) > 30:
        raise ValueError("请填写 1 至 30 字的标题。")
    video = a.command == "publish-video" or (a.command == "plan" and bool(a.video))
    if video and (not a.video or a.images) or not video and (a.video or not a.images):
        raise ValueError("视频请指定 --video，图文请指定 --images。")
    files = [a.video] if video else [x.strip() for x in a.images.split(",")]
    if not all(name and Path(name).is_file() and Path(name).stat().st_size for name in files):
        raise ValueError("请提供可读取的非空本地素材。")
    if not video:
        from PIL import Image
        for path in files:
            try:
                with Image.open(path) as image:
                    image.verify()
            except (OSError, SyntaxError, Image.DecompressionBombError):
                raise ValueError("存在无法验证的图片，请检查素材。") from None
    tags = [t.strip() for t in (a.tags or "").split(",") if t.strip()]
    from content_guard import scan
    findings = scan("\n".join([a.title, a.content or "", *tags]))
    if not a.rehearsal_report:
        return {"manual": True, "media": len(files), "warnings": len(findings), "message": MANUAL}
    from publish_rehearsal import save_report
    report = save_report("抖音", a.title, "video" if video else "image", len(files), findings,
                         a.fictional, body=(a.content or "") if a.handoff else None, tags=tags)
    return {"review": report}


def main():
    args = parser().parse_args()
    try:
        result = describe(args)
    except ValueError as error:
        result = {"error": str(error)}
    except OSError:
        result = {"error": "无法读取素材或保存交接单。"}
    print(json.dumps(dict(offline=True, draft=False, published=False, **result), ensure_ascii=False))
    if "error" in result:
        print(result["error"], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
