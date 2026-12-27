#!/usr/bin/env python3
"""Summarize supplied asset-rights evidence without granting publication access."""

import argparse
import json
from pathlib import Path


def measure(assets):
    if not isinstance(assets, list) or not assets:
        raise ValueError('assets 必须是非空列表')
    rows, seen = [], set()
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError('每项素材必须提供对象记录')
        identifier = asset.get('id')
        if not isinstance(identifier, str) or not identifier.strip() or identifier.strip() in seen:
            raise ValueError('每个素材 id 必须非空且唯一')
        seen.add(identifier.strip())
        evidence = asset.get('evidence')
        if evidence is not None and not isinstance(evidence, dict):
            raise ValueError(f'素材 {identifier} 的 evidence 必须是对象或 null')
        if type(asset.get('creditAttached', False)) is not bool:
            raise ValueError(f'素材 {identifier} 的 creditAttached 必须是布尔值')
        evidence = evidence or {}
        has_terms = all(isinstance(evidence.get(key), str) and evidence[key].strip()
                        for key in ('source', 'issuer', 'terms'))
        if not has_terms or type(evidence.get('creditRequired')) is not bool:
            action = 'verify-or-replace'
        elif evidence['creditRequired'] and not asset.get('creditAttached', False):
            action = 'add-credit'
        else:
            action = 'review-documented-terms'
        rows.append({'id': identifier, 'action': action})
    return {'assets': rows,
            'unresolved': [row['id'] for row in rows if row['action'] != 'review-documented-terms']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='包含 assets 列表的 JSON 文件')
    args = parser.parse_args()
    try:
        source = json.loads(args.source.read_text(encoding='utf-8'))
        if not isinstance(source, dict):
            raise ValueError('素材来源记录应为对象')
        result = measure(source.get('assets'))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
