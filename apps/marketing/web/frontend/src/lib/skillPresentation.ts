/** Show the concise purpose when the catalog description is written for operators. */
export function skillDescription(description: string | undefined, name?: string): string {
  if (name === 'text-condenser') return '将长文精简成摘要，提取适合分享的原句。';
  const first = (description || '').trim().split(/[。！？\n]/, 1)[0].trim();
  if (!first || /\b(?:API|SDK|CLI|JSON|HTML|CSS|SKILL|URL)\b|脚本|命令|代码|路径|模型调用|当用户|时使用|时调用/i.test(first)) {
    return '填写你的需求，即可开始。';
  }
  return first.length > 80 ? `${first.slice(0, 80)}…` : first;
}
