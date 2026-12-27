"""Read authorized work lists with the official Douyin CLI."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from easel.trends.protocol import MAX_BYTES, CollectorError, safe_json, utc_now, validate_payload

COMMANDS = {"favorites": ("user", "favorites", "Items"), "published": ("video", "list", "AwemeList")}
EXIT_ERRORS = {10: "douyin_cli_missing", 11: "douyin_cli_auth", 12: "douyin_cli_failed",
               13: "invalid_response", 14: "output_too_large", 15: "timeout", 16: "douyin_cli_config"}


def trend_payload(response: object, collection: str) -> dict:
    """Use the CLI envelope and the official work-list response observed in 1.0.12."""
    if not isinstance(response, dict) or type(response.get("ok")) is not bool:
        raise CollectorError("invalid_response")
    if not response["ok"]:
        error = response.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        raise CollectorError("douyin_cli_auth" if code == "AUTH_REQUIRED" else "douyin_cli_failed")
    body = response.get("data")
    if not isinstance(body, dict):
        raise CollectorError("invalid_response")
    if body.get("err_no") != 0:
        raise CollectorError("douyin_cli_failed")

    data = body.get("data")
    if not isinstance(data, dict):
        raise CollectorError("invalid_response")
    list_name = COMMANDS[collection][2]
    rows = data.get(list_name)
    # Filtered results may omit the list while explicitly returning no item IDs.
    if rows is None and data.get("ItemIds") == [] and data.get("HasMore") is False:
        rows = []
    if not isinstance(rows, list) or len(rows) > 30:
        raise CollectorError("invalid_response")

    items = []
    for row in rows:
        info = row.get("ItemInfo") if isinstance(row, dict) else None
        base = info.get("BaseInfo") if isinstance(info, dict) else None
        if not isinstance(base, dict):
            continue
        raw_id = base.get("Id")
        identifier = str(raw_id) if type(raw_id) in (int, str) else ""
        if not re.fullmatch(r"[1-9][0-9]{0,19}", identifier):
            continue
        title = next((value.strip() for key in ("ItemTitle", "Desc", "Caption")
                      if isinstance(value := base.get(key), str) and value.strip()), f"抖音作品 {identifier}")
        title = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", title)[:1000].strip()
        published = None
        if type(seconds := base.get("CreateTime")) is int and 0 < seconds < 253402300800:
            published = datetime.fromtimestamp(seconds, timezone.utc).isoformat()
        stats = info.get("StatisticsInfo")
        likes = stats.get("DiggCountI64") if isinstance(stats, dict) else None
        heat = {"value": likes, "text": f"{likes} 赞", "unit": "赞"} if type(likes) is int and 0 <= likes <= 2**53 - 1 else {}
        share = info.get("ShareInfo")
        share_url = share.get("Url") if isinstance(share, dict) else None
        media = "video"
        if isinstance(share_url, str):
            try:
                if urlsplit(share_url).path.rstrip("/").endswith(f"/note/{identifier}"):
                    media = "note"
            except ValueError:
                pass
        items.append({"id": identifier, "title": title or f"抖音作品 {identifier}",
                      "url": f"https://www.douyin.com/{media}/{identifier}", "published_at": published, "heat": heat})
    if rows and not items:
        raise CollectorError("invalid_response")
    return validate_payload({"version": 1, "fetched_at": utc_now(), "items": items})


def collect_collection(binary: Path, collection: str, count: int) -> dict:
    config_dir = Path(os.environ.get("DOUYIN_OPEN_CLI_CONFIG_DIR", ""))
    if not config_dir.is_absolute() or not config_dir.is_dir():
        raise CollectorError("douyin_cli_config")
    command = [str(binary), *COMMANDS[collection][:2], "--count", str(count), "--output", "json"]
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                                    cwd=config_dir, timeout=25, check=False)
        except OSError:
            raise CollectorError("douyin_cli_missing") from None
        except subprocess.TimeoutExpired:
            raise CollectorError("timeout") from None
        output.seek(0)
        raw = output.read(MAX_BYTES + 1)
    if not raw:
        raise CollectorError("douyin_cli_failed")
    payload = trend_payload(safe_json(raw), collection)
    if result.returncode:
        raise CollectorError("douyin_cli_failed")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--collection", choices=COMMANDS, default="favorites")
    parser.add_argument("--count", type=int, choices=range(1, 31), default=10)
    args = parser.parse_args()
    if not args.binary.is_absolute():
        return 10
    try:
        payload = collect_collection(args.binary, args.collection, args.count)
    except CollectorError as error:
        return next((status for status, code in EXIT_ERRORS.items() if code == error.code), 12)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
