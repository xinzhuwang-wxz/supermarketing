#!/usr/bin/env python3
"""Check that a text revision consists solely of specified literal replacements."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared/scripts"))
from output_paths import source_path  # noqa: E402


def check(before: str, after: str, edits: list[dict]) -> list[str]:
    """Compare the revision to the requested replacements applied in order."""
    expected = before
    if not isinstance(edits, list) or not edits:
        return ['At least one replacement is required.']
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            return [f'Edit {index}: expected an object.']
        old, new, count = edit.get('old'), edit.get('new'), edit.get('count', 1)
        if not isinstance(old, str) or not old or not isinstance(new, str) or type(count) is not int or count < 1:
            return [f'Edit {index}: nonempty old text, new text, and positive count required.']
        if expected.count(old) != count:
            return [f'Edit {index}: old text occurrence count does not match.']
        expected = expected.replace(old, new, count)
    return [] if after == expected else ['Revision includes changes outside the specified replacements.']


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('edits', type=Path, help='JSON array of old/new/count replacements')
    args = parser.parse_args()
    try:
        errors = check(source_path(args.before).read_bytes().decode('utf-8'), source_path(args.after).read_bytes().decode('utf-8'), json.loads(source_path(args.edits).read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        print(f'Invalid input: {exc}')
        return 2
    if errors:
        print('\n'.join(errors))
        return 1
    print('Revision matches the specified replacements. Verify that replacements reflect the user request.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
