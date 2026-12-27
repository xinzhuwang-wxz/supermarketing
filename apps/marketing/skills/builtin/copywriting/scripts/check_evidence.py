#!/usr/bin/env python3
"""Check that a draft's ordered segments have traceable evidence references."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared/scripts"))
from output_paths import source_path  # noqa: E402


def check(draft: str, sources: dict[str, str], segments: list[dict]) -> list[str]:
    """Return structural errors; semantic support still requires human review."""
    errors = []
    if not isinstance(segments, list) or not segments:
        return ['Segments must be a nonempty list.']
    if any(not isinstance(segment, dict) for segment in segments):
        return ['Each segment must be an object.']
    if any(not isinstance(segment.get('text'), str) for segment in segments) or ''.join(segment['text'] for segment in segments) != draft:
        errors.append('Segments must reproduce the complete draft in order.')
    for i, segment in enumerate(segments, 1):
        if not isinstance(segment, dict) or not isinstance(segment.get('text'), str) or not segment['text']:
            errors.append(f'Segment {i}: text is required.')
            continue
        kind = segment.get('kind')
        if kind not in ('fact', 'creative'):
            errors.append(f'Segment {i}: kind must be fact or creative.')
        elif kind == 'fact':
            source, quote = segment.get('source'), segment.get('quote')
            if source not in sources or not isinstance(quote, str) or not quote.strip() or quote not in sources[source]:
                errors.append(f'Segment {i}: exact nonempty source quote required.')
            elif segment['text'] != quote:
                errors.append(f'Segment {i}: factual text must match its source quote exactly; separate surrounding creative text.')
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ledger', type=Path, help='JSON with draft, sources and segments')
    args = parser.parse_args()
    try:
        ledger = json.loads(source_path(args.ledger).read_text(encoding='utf-8'))
        draft_path = source_path(ledger['draft'])
        draft = draft_path.read_text(encoding='utf-8')
        sources = {}
        for name, value in ledger['sources'].items():
            path = source_path(value)
            if draft_path.samefile(path):
                raise ValueError('草稿本身不能作为事实依据')
            sources[name] = path.read_text(encoding='utf-8')
        errors = check(draft, sources, ledger['segments'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f'Invalid ledger: {exc}')
        return 2
    if errors:
        print('\n'.join(errors))
        return 1
    print('Evidence references and draft coverage checked. Review creative segments and assembled sentences for added claims manually.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
