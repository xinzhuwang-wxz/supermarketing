import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, request } from '../lib/api';
import { downloadRecoveryEvidence } from '../lib/recoveryEvidence';

const maxBatchBytes = 2 * 1024 * 1024;
const maxBatchEntries = 100;

type Coverage = { eligible: number; missingCount: number; missing: { requestId: string; workId: string }[] };
type AccountEvidenceExport = { entries: unknown[]; coverage: Coverage };

export default function RecoveryEvidenceBatch({ endpoint, watermark, scope = 'work' }: {
  endpoint: string;
  watermark: number;
  scope?: 'work' | 'account';
}) {
  const byAccount = scope === 'account';
  const requestInProgress = useRef<AbortController | null>(null);
  const [pending, setPending] = useState(false);
  const [downloaded, setDownloaded] = useState(0);
  const [coverage, setCoverage] = useState<Coverage | null>(null);
  const [error, setError] = useState('');
  useEffect(() => () => requestInProgress.current?.abort(), []);

  async function merge(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (requestInProgress.current) return;
    setError('');
    setDownloaded(0);
    setCoverage(null);
    const files = new FormData(event.currentTarget).getAll('files').filter(
      (value): value is File => value instanceof File && Boolean(value.name),
    );
    if (files.length < (byAccount ? 1 : 2)) {
      setError(byAccount ? '请选择对账证据文件。' : '请选择至少两份对账证据文件。');
      return;
    }
    if (files.length > maxBatchEntries || files.reduce((total, file) => total + file.size, 0) > maxBatchBytes) {
      setError('每批最多 100 份文件，合计不得超过 2 MiB。');
      return;
    }

    const controller = new AbortController();
    requestInProgress.current = controller;
    setPending(true);
    try {
      const entries: unknown[] = [];
      for (const file of files) {
        const parsed: unknown = JSON.parse(await file.text());
        if (!Array.isArray(parsed) || !parsed.length) throw new SyntaxError('Expected an evidence array');
        if (entries.length + parsed.length > maxBatchEntries) {
          setError('每批最多核对 100 条原请求。');
          return;
        }
        entries.push(...parsed);
      }
      if (controller.signal.aborted) return;
      const response = await request<unknown[] | AccountEvidenceExport>(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ watermark, entries, ...(byAccount ? { includeCoverage: true } : {}) }),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      const result = Array.isArray(response) ? response : response.entries;
      if (!Array.isArray(response)) setCoverage(response.coverage);
      downloadRecoveryEvidence(result, `recovery-evidence-${watermark}-${byAccount ? 'account-batch' : 'batch'}.json`);
      setDownloaded(result.length);
    } catch (failure) {
      if (controller.signal.aborted) return;
      if (failure instanceof SyntaxError) setError('对账证据文件须包含有效的 JSON 数组。');
      else if (failure instanceof ApiError && !failure.message.includes('[object Object]')) setError(failure.message);
      else setError('无法核对对账证据，请检查文件后重试。');
    } finally {
      requestInProgress.current = null;
      if (!controller.signal.aborted) setPending(false);
    }
  }

  return <details>
    <summary>{byAccount ? '合并本号不同作品证据' : '合并对账证据'}</summary>
    <form onSubmit={merge} onChange={() => { setError(''); setDownloaded(0); setCoverage(null); }}>
      <fieldset disabled={pending}>
        <legend>{byAccount ? '核对当前经营账号的原请求' : '核对当前作品的原请求'}</legend>
        <label>对账证据 JSON 文件{' '}
          <input type="file" name="files" accept=".json,application/json" multiple required />
        </label>
        <p>{byAccount ? '选择本号各作品已下载的证据，按同一恢复水位核对后合并。' : '选择本作品已下载的对账证据，按当前水位核对后合并。'}</p>
        <button type="submit" className="btn btn-sm">{pending ? '正在核对…' : '核对并下载合并文件'}</button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {coverage ? <>
        <p role="status">本号已覆盖 {downloaded} / {coverage.eligible} 条原请求
          {coverage.missingCount > 0 ? `，尚缺 ${coverage.missingCount} 条` : ''}。外发仍暂停。</p>
        {coverage.missing.length > 0 && <>
          <ul>{coverage.missing.map(row => <li key={row.requestId}>原请求 {row.requestId} · 作品 {row.workId}</li>)}</ul>
          {coverage.missingCount > coverage.missing.length && <p>以上显示前 {coverage.missing.length} 条缺少证据的请求。</p>}
        </>}
      </> : downloaded > 0 && <p role="status">已核对 {downloaded} 条原请求，可交给管理员审核提交。外发仍暂停。</p>}
    </form>
  </details>;
}
