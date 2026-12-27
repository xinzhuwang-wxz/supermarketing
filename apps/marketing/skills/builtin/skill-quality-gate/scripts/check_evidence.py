#!/usr/bin/env python3
"""Check explicitly classified efficacy evidence for manual review."""

import json
import sys


def check_evidence(evidence):
    if not isinstance(evidence, dict):
        raise ValueError('Evidence must be a JSON object')
    category = evidence.get('operatorCategory')
    if not isinstance(category, str) or not category.strip():
        raise ValueError('请提供审核类别，缺少类别时无法判断是否需要人工核验')
    if category.strip() != 'explicit health efficacy claim':
        return {'manualVerificationRequired': False, 'issue': None}
    quote, source = evidence.get('quote'), evidence.get('source')
    if not isinstance(quote, str) or not quote.strip() or not isinstance(source, str) or not source.strip():
        raise ValueError('Explicit efficacy evidence requires the source and exact claim')
    support = evidence.get('supportingEvidence')
    if support == 'supporting evidence supplied':
        return {'manualVerificationRequired': False, 'issue': None}
    if support != 'no supporting evidence supplied':
        raise ValueError('Explicit efficacy evidence requires a supporting-evidence status')
    return {'manualVerificationRequired': True,
            'issue': {'type': '疗效声明待核实', 'severity': 'medium', 'text': quote,
                      'reason': f'{source} 中的明确疗效声明未提供佐证，待人工核实。',
                      'suggestion': '删除该声明，或补充可核验的依据并交人工核实。'}}


if __name__ == '__main__':
    try:
        print(json.dumps(check_evidence(json.load(sys.stdin)), ensure_ascii=False))
    except ValueError as error:
        print(str(error), file=sys.stderr)
        sys.exit(2)
