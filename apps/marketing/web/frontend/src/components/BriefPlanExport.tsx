import './BriefPlan.css'
import { useState, type FormEvent } from 'react';
import BriefPlanEditor, { type BriefPayload } from './BriefPlanEditor';
import { request } from '../lib/api';

const inputs = [
  { name: 'brief', label: '原需求', accept: '.md,.txt' },
  { name: 'requirements', label: '确认口径', accept: '.json' },
  { name: 'drafts', label: '各篇草稿及证据', accept: '.json' },
] as const;

type Receipt = { path: string; sha256: string; status: 'draft'; editorReview: 'required' };

export default function BriefPlanExport() {
  const [mode, setMode] = useState('files');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState<Receipt | null>(null);

  function clear() {
    setError('');
    setSaved(null);
  }

  async function submit(payload: () => BriefPayload | Promise<BriefPayload>) {
    if (pending) return;
    setPending(true);
    clear();
    try {
      setSaved(await request<Receipt>('/api/skills/skill-content-strategy/brief-plan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(await payload()),
      }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '无法保存待审稿，请重试。');
    } finally {
      setPending(false);
    }
  }

  function exportFiles(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void submit(async () => {
      const [brief, requirements, drafts] = await Promise.all(inputs.map(async ({ name, label }) => {
        const file = form.get(name);
        if (!(file instanceof File) || !file.size) throw new Error('请选择' + label + '文件。');
        if (file.size > 800000) throw new Error(label + '文件超过单份大小上限。');
        return new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      }));
      return { brief, requirements, drafts };
    });
  }

  return <details className="panel brief-plan">
    <summary className="panel-title">导出确认口径的待审方案</summary>
    <label className="field-label">资料提交方式
      <select className="field sm-field" value={mode} disabled={pending} onChange={event => {
        setMode(event.target.value);
        clear();
      }}>
        <option value="files">上传资料文件</option>
        <option value="editor">在界面填写</option>
      </select>
    </label>
    <form hidden={mode !== 'files'} onSubmit={exportFiles} onChange={clear}>
      <fieldset disabled={pending}>
        {inputs.map(({ name, label, accept }) => <label className="field-label" key={name}>
          {label}<input className="field sm-field" type="file" accept={accept} name={name} required />
        </label>)}
        <button className="sm-btn sm-btn--primary">{pending ? '正在保存…' : '保存待审稿'}</button>
      </fieldset>
    </form>
    <div hidden={mode !== 'editor'}>
      <BriefPlanEditor pending={pending} inactive={mode !== 'editor'} submit={submit} clear={clear} />
    </div>
    {error && <p role="alert" className="notice-error">{error}</p>}
    {saved && <p role="status">待审稿已保存。 <a href={'#/outputs/' + encodeURIComponent(saved.path)}>在内容库打开待审稿</a></p>}
  </details>;
}
