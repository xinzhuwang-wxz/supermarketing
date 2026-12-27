import { useEffect, useState } from 'react';
import { attachIdeaFeedback, fetchIdeas, type Idea } from '../lib/api';

export default function ReportIdeaLink({ account, reportId, publicationId }: {
  account: string; reportId: string; publicationId: string;
}) {
  const [open, setOpen] = useState(false);
  const [ideas, setIdeas] = useState<Idea[] | null>(null);
  const [choice, setChoice] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  useEffect(() => {
    if (!open) return;
    let active = true;
    fetchIdeas().then(rows => {
      if (active) setIdeas(rows);
    }).catch(() => {
      if (active) setMessage('暂时无法读取选题。可收起后重新打开。');
    });
    return () => { active = false; };
  }, [open]);

  const options = ideas?.filter(idea => idea.accountId === account && (!idea.feedbackSource || (
    idea.feedbackSource.reportId === reportId && idea.feedbackSource.publicationId === publicationId)));
  async function attach() {
    if (!choice || busy) return;
    setBusy(true);
    setMessage('');
    try {
      const saved = await attachIdeaFeedback(choice, reportId, publicationId);
      setIdeas(rows => rows?.map(idea => idea.id === saved.id ? saved : idea) ?? [saved]);
      setMessage('已固定选题的报告来源。');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : '未确认是否已关联，可重试。');
    } finally {
      setBusy(false);
    }
  }
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>关联后续选题</summary>
    {options && <>
      <label>本号后续选题 <select value={choice} disabled={busy} onChange={event => setChoice(event.target.value)}>
        <option value="">{options.length ? '选择已有选题' : '暂无可关联选题'}</option>
        {options.map(idea => <option key={idea.id} value={idea.id}>{idea.title} · {idea.id.slice(0, 6)}</option>)}
      </select></label>
      <button type="button" className="btn btn-sm" disabled={!choice || busy} onClick={() => void attach()}>保存报告来源</button>
    </>}
    {message && <p role="status">{message}</p>}
  </details>;
}
