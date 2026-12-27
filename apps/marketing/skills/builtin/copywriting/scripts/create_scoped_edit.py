#!/usr/bin/env python3
"""Create a new text draft by applying only explicit literal replacements."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared/scripts"))
from output_paths import delivery_path, source_path  # noqa: E402


def apply_edits(before: str, edits: object) -> str:
    """Apply uniquely located replacements, rejecting ambiguous requests."""
    if not isinstance(edits, list) or not edits:
        raise ValueError('At least one replacement is required.')
    result = before
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            raise ValueError(f'Edit {index}: expected an object.')
        old, new = edit.get('old'), edit.get('new')
        if not isinstance(old, str) or not old or not isinstance(new, str):
            raise ValueError(f'Edit {index}: nonempty old text and new text required.')
        if result.count(old) != 1:
            raise ValueError(f'Edit {index}: old text must occur exactly once; add context.')
        result = result.replace(old, new, 1)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('edits', type=Path, help='JSON array of old/new replacements')
    args = parser.parse_args()
    try:
        source = source_path(args.source).read_bytes().decode('utf-8')
        edits = json.loads(source_path(args.edits).read_text(encoding='utf-8'))
        result = apply_edits(source, edits)
        with delivery_path(args.destination).open('xb') as target:
            target.write(result.encode('utf-8'))
    except (OSError, ValueError, TypeError) as exc:
        print(f'Edit not completed: {exc}')
        return 1
    print('New draft created. Verify replacements reflect the user request and review the resulting file.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
