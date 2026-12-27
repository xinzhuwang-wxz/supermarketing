"""核对匿名样本、提案和许可，仅在本机生成内审文本。"""
import argparse
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urlsplit


def normalized(value):
    return ''.join(
        char.lower() for char in unicodedata.normalize('NFKC', value)
        if char.isalnum()
    )


def candidate_text(candidate, field, source_id, quote):
    value = candidate.get(field)
    if not isinstance(value, str) or len(value.splitlines()) != 1:
        raise ValueError(f'{source_id} 的 {field} 必须是一行具体描述')
    value = value.strip()
    if normalized(value) in {
        '', '无', '无须补证', '无需补证', '没有', '暂无', '不需要', '待定', '待补',
        '待补证', '需补证', '略', 'na', 'none', 'todo', normalized(quote),
    }:
        raise ValueError(f'{source_id} 的 {field} 缺少具体描述')
    return value


def render_reference(reference, source_id, quote):
    if not isinstance(reference, dict):
        raise ValueError(f'{source_id} 的素材参考必须是对象')
    label = candidate_text(reference, 'label', source_id, quote)
    observation = candidate_text(reference, 'observation', source_id, quote)
    url = reference.get('url')
    if not isinstance(url, str) or re.search(r'[\s\x00-\x1f\x7f<>"\\]', url):
        raise ValueError(f'{source_id} 的素材参考需要公开 HTTPS 页面地址')
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme == 'https' and parsed.hostname and '.' in parsed.hostname
            and parsed.username is None and parsed.password is None and not parsed.query and not parsed.fragment
        ):
            return ['', f'素材参考：{label} <{url}>', '', f'已见画面：{observation}']
    except ValueError:
        pass
    raise ValueError(f'{source_id} 的素材参考需要公开 HTTPS 页面地址')


def permission_note(permissions, source_id, quote, reference, simulation):
    if source_id not in permissions:
        return '许可：未确认（原文与素材对外引用）。'
    item = permissions[source_id]
    if not isinstance(item, dict) or not reference or item.get('url') != reference['url'] or item.get('quote') != quote:
        raise ValueError(f'{source_id} 的许可与原句或来源地址不一致')
    if item.get('subject') not in ('原句', '素材'):
        raise ValueError(f'{source_id} 须单独说明许可覆盖原句还是素材')
    subject = item['subject']
    other = '素材' if subject == '原句' else '原句'
    use = candidate_text(item, 'scope', source_id, quote)
    proof = candidate_text(item, 'evidence', source_id, quote)
    if item.get('confirmed') is not True:
        raise ValueError(f'{source_id} 的许可未经核对，请保留未确认状态')
    label = '模拟许可记录' if simulation else '用户提供的许可记录'
    return f'{label} · {subject}仅限「{use}」。依据：{proof}。{other}许可未确认，其他用途另核。'


def render(manifest):
    if not isinstance(manifest, dict):
        raise ValueError('输入必须是 JSON 对象')
    samples = manifest.get('samples')
    if not isinstance(samples, dict) or not samples:
        raise ValueError('缺少带来源编号的评论，请先提供样本')
    proposals = manifest.get('proposals')
    if not isinstance(proposals, dict) or proposals.keys() != samples.keys():
        raise ValueError('每个来源编号必须对应一条选题候选')
    references = manifest.get('references', {})
    if not isinstance(references, dict) or references.keys() - samples.keys():
        raise ValueError('素材参考的编号必须对应已有样本')
    permissions = manifest.get('permissions', {})
    if not isinstance(permissions, dict) or permissions.keys() - samples.keys():
        raise ValueError('许可记录的编号必须对应已有样本')
    simulation = manifest.get('simulation')
    if not isinstance(simulation, bool):
        raise ValueError('请明确 simulation 为 true（虚构）或 false（用户提供样本）')
    scope = '来源：用户提供的虚构演练样本。' if simulation else '来源：用户提供的样本，来源待核实。'
    lines = ['# UGC 选题内审', '', scope, '以下补证计划均待执行，供人工复核。']
    for source_id, quote in samples.items():
        if not re.fullmatch(r'[\w-]+', source_id):
            raise ValueError('来源编号必须由文字、数字、连字符或下划线组成')
        if not isinstance(quote, str) or not quote.strip() or len(quote.splitlines()) != 1:
            raise ValueError(f'{source_id} 缺少单行原句')
        candidate = proposals[source_id]
        if not isinstance(candidate, dict):
            raise ValueError(f'{source_id} 的选题候选必须是对象')
        idea = candidate_text(candidate, 'idea', source_id, quote)
        evidence = candidate_text(candidate, 'evidenceNeeded', source_id, quote)
        check = candidate_text(candidate, 'evidenceCheck', source_id, quote)
        if normalized(evidence) == normalized(check):
            raise ValueError(f'{source_id} 的补证与核验标准须各自具体描述')
        lines.extend(['', f'## {source_id}', '', f'原句：“{quote}”'])
        if source_id in references:
            lines.extend(render_reference(references[source_id], source_id, quote))
        lines.extend([
            '',
            f'选题参考：{idea}', '', f'补证：{evidence}', '',
            f'核验标准：{check}', '',
            permission_note(permissions, source_id, quote, references.get(source_id), simulation),
        ])
    return '\n'.join(lines) + '\n'


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'JSON 字段重复：{key}')
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    args = parser.parse_args()
    try:
        report = render(json.loads(args.manifest.read_text(encoding='utf-8'), object_pairs_hook=unique_keys))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    sys.stdout.write(report)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
