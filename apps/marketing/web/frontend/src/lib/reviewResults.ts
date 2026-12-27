/** A provider failure in one review must preserve the completed report from its sibling. */
export class IncompleteReview extends Error {}

export async function reviewResults(
  general: Promise<{response:string}>,
  persona: Promise<{response:string}> | null,
  showSkipped = false,
): Promise<string> {
  const results = await Promise.allSettled(persona ? [general, persona] : [general]);
  const sections = results.map((result, index) => {
    const label = index === 0 ? '通用审阅' : '人设一致性';
    if (result.status === 'rejected') {
      const reason = result.reason instanceof Error ? result.reason.message : '请重试此项';
      return `## ${label}\n\n${label}未完成：${reason}`;
    }
    return index === 0 ? result.value.response : '## 人设一致性\n\n' + result.value.response;
  });
  if (!persona && showSkipped) sections.push('## 人设一致性\n\n未选择画像，已跳过人设一致性检查。');
  const report = sections.join('\n\n---\n\n');
  if (results.some(result => result.status === 'rejected')) throw new IncompleteReview(report);
  return report;
}
