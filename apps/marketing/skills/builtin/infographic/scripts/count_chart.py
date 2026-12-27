"""Render cited counts with the editorial workflow's original denominator."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from easel.infographic_evidence import count_image  # noqa: E402
from skills.shared.scripts.output_paths import delivery_path, source_path  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        story = json.loads(source_path(args.data).read_bytes())
        if not isinstance(story, dict) or args.output.suffix.lower() != ".png":
            raise ValueError("请提供含来源与图表的 JSON 对象并指定 PNG 文件")
        result = count_image(story)
        target = delivery_path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(result["content"])
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(target, result["caption"])


if __name__ == "__main__":
    main()
