import { useEffect, useState } from 'react';
import { attachScheduleIdea, fetchIdeas, request } from '../lib/api';
import type { Idea, ScheduleItem } from '../lib/api';

export default function ScheduleIdeaSource({ item, onAttached }: {
  item: ScheduleItem;
  onAttached: (item: ScheduleItem) => void;
}) {
  const [ideas, setIdeas] = useState<Idea[] | null>(null);
  const [choice, setChoice] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [reportStatus, setReportStatus] = useState('');
  const [checkingReport, setCheckingReport] = useState(false);
  useEffect(() => {
    let current = true;
    fetchIdeas().then(rows => {
      if (current) setIdeas(rows);
    }).catch(() => {
      if (current) setError('暂时无法读取来源选题。');
    });
    return () => { current = false; };
  }, [attempt]);

  const choices = ideas?.filter(idea => (idea.accountId || '') === (item.accountId || ''));
  const linked = choices?.find(idea => idea.id === item.ideaId);
  const evidence = linked?.feedbackSource;
  async function checkReport() {
    if (!evidence || checkingReport) return;
    setCheckingReport(true);
    setReportStatus('');
    try {
      const replay = await request<{ verified: boolean; report: { inputManifestSha256: string } }>(
        '/api/feedback/reports/' + encodeURIComponent(evidence.reportId) + '/reproduce');
      setReportStatus(replay.verified && replay.report.inputManifestSha256 === evidence.inputManifestSha256
        ? '已复算选题来源报告，输入一致。' : '报告返回与选题来源摘要不符。');
    } catch (failure) {
      setReportStatus(failure instanceof Error ? failure.message : '暂时无法复算来源报告。');
    } finally {
      setCheckingReport(false);
    }
  }
  async function attach() {
    if (!choice || saving) return;
    setSaving(true);
    setError('');
    try {
      onAttached(await attachScheduleIdea(item.id, choice));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '未确认选题是否已关联，可重试。');
    } finally {
      setSaving(false);
    }
  }

  return <section aria-label="来源选题">
    {item.ideaId && <p>来源选题 ID：{item.ideaId}</p>}
    {error && <p role="alert">{error} {!ideas && <button type="button" className="btn btn-sm" onClick={() => {
      setError(''); setAttempt(value => value + 1);
    }}>重新读取选题</button>}</p>}
    {!ideas && !error && <p role="status">正在读取选题…</p>}
    {linked && <details><summary>查看来源选题</summary><p>{linked.title}</p><p>{linked.note}</p>
      {evidence && <>
        <p>来源报告 {evidence.reportId} · {evidence.windowStart} 至 {evidence.windowEnd}</p>
        <a href={evidence.workLink} target="_blank" rel="noreferrer">报告原作品</a>{' '}
        <button type="button" className="btn btn-sm" disabled={checkingReport} onClick={() => void checkReport()}>复算来源报告</button>
        {reportStatus && <p role="status">{reportStatus}</p>}
      </>}
    </details>}
    {item.ideaId && ideas && !linked && <p>当前账号未找到该来源选题。</p>}
    {!item.ideaId && choices && <>
      <label className="field-label">关联本号选题
        <select className="field" value={choice} disabled={saving} onChange={event => setChoice(event.target.value)}>
          <option value="">{choices.length ? '选择来源选题' : '本号暂无选题'}</option>
          {choices.map(idea => <option key={idea.id} value={idea.id}>{idea.title}</option>)}
        </select>
      </label>
      <button type="button" className="btn btn-sm" disabled={!choice || saving} onClick={() => void attach()}>关联选题</button>
    </>}
  </section>;
}
