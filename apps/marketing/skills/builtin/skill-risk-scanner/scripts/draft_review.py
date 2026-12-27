#!/usr/bin/env python3
"""Save a text-only marketing review and a rewrite limited to confirmed facts."""

import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'shared' / 'scripts'))
from output_paths import OUTPUTS_DIR, validate_output_path  # noqa: E402


REVIEW_NOTES = {
    'absolute': '比较范围与依据未确认，删去绝对化或领先断言。',
    'effect': '效果及支持证据未确认，删去功效承诺与暗示。',
    'sales': '销量及统计口径未确认，删去数字与销量断言。',
    'testimonials': '真实评价、来源及引用许可未确认，暂不引用。',
    'availability': '品项、时间、渠道或到店条件未确认，核实后再写。',
    'other': '原稿之外的依据未确认，暂不写入改稿。',
}


def save_review(data):
    if not isinstance(data, dict):
        raise ValueError('请提供文案审核数据')
    source, facts, claims = (data.get(field) for field in ('source', 'facts', 'claims'))
    fictional = data.get('fictional', False)
    if (not isinstance(source, str) or not source.strip()
            or not isinstance(fictional, bool)
            or not isinstance(facts, list)
            or any(not isinstance(fact, str) or not fact.strip() for fact in facts)
            or not isinstance(claims, list) or not claims):
        raise ValueError('请提供原稿、确认事实清单和至少一条待核实引文')

    scope = '虚构稿件，仅供内审演练。' if fictional else '本次仅审阅提交的文字。'
    report = ['# 营销稿内审', '', f'范围：{scope}', '', '## 逐句审核', '']
    validated_claims = []
    for claim in claims:
        if not isinstance(claim, dict):
            raise ValueError('每条待核实引文须提供原文及审核类别')
        quote, kind = claim.get('quote'), claim.get('kind')
        if (not isinstance(quote, str) or not quote.strip() or quote not in source
                or not isinstance(kind, str) or kind not in REVIEW_NOTES):
            raise ValueError('引文必须逐字出自原稿，并使用支持的审核类别')
        if any(quote.strip() in fact for fact in facts):
            raise ValueError('确认事实包含待核实引文，请先核对两份清单')
        validated_claims.append((quote, kind))

    sentences = re.findall(r'[^。！？!?；;\n]+[。！？!?；;]*', source)
    reviewed = set()
    for sentence in (part.strip() for part in sentences if part.strip()):
        report.append(f'- 「{sentence}」')
        matching_claims = [(quote, kind) for quote, kind in validated_claims if quote in sentence]
        if matching_claims:
            reviewed.update(matching_claims)
            report.extend(f'  - 「{quote}」：{REVIEW_NOTES[kind]}' for quote, kind in matching_claims)
        elif re.match(r'^(现在|立即|马上|快来|欢迎|到店|赶快)', sentence):
            report.append(f"  - {REVIEW_NOTES['availability']}")
        else:
            report.append('  - 本轮未单列具体主张。定稿前仍需核对有无需要证据的表述。')

    # A single evidence quote can span multiple sentences or a paragraph break.
    remaining = [claim for claim in validated_claims if claim not in reviewed]
    if remaining:
        report.extend(['', '## 跨句及其他待核实引文', ''])
        report.extend(f'- 「{quote}」：{REVIEW_NOTES[kind]}' for quote, kind in remaining)

    confirmed = [fact.strip() for fact in facts]
    report.extend(['', '## 原稿之外已确认的事实', '',
                   *([f'- {fact}' for fact in confirmed] or ['本轮没有可用于定稿的已确认事实。']),
                   '', '## 核验范围', '',
                   '原创性、著作权、商标、素材授权及平台审核结果：未核验。',
                   '', '## 送审原稿', '', source])
    draft = ['# 修改稿（仅供内审）', '']
    if fictional:
        draft.extend(['虚构稿件，仅供内审演练。', ''])
    if confirmed:
        draft.extend(confirmed)
    else:
        draft.extend(['- [品牌及品项名称待确认]', '- [拟传达的产品信息及依据待确认]',
                      '- [如需写明时间、地点或参与方式，先确认相关信息]'])
    draft.extend(['', '由编辑核对事实及适用规则后再定稿。'])

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='营销稿内审-', dir=OUTPUTS_DIR))
    files = []
    for name, lines in (('审核报告.md', report), ('修改稿.md', draft)):
        target = validate_output_path(folder / name)
        target.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        files.append(target.relative_to(OUTPUTS_DIR.resolve()).as_posix())
    return {'files': files}


if __name__ == '__main__':
    try:
        print(json.dumps(save_review(json.load(sys.stdin)), ensure_ascii=False))
    except ValueError as error:
        raise SystemExit(str(error)) from None
