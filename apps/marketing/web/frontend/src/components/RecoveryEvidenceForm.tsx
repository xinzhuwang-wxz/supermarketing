import { formText } from '../lib/inputText'
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, request } from '../lib/api';
import { downloadRecoveryEvidence } from '../lib/recoveryEvidence';

type Outcome = 'confirmed' | 'not_sent';
type EvidenceEntry = {
  seq: number;
  request: string;
  outcome: Outcome;
  evidence: string;
  receipt?: object;
};

export default function RecoveryEvidenceForm({ endpoint, watermark, seq, requestId, cancellation }: {
  endpoint: string;
  watermark: number;
  seq: number;
  requestId: string;
  cancellation: boolean;
}) {
  const [outcome, setOutcome] = useState<Outcome>('confirmed');
  const [pending, setPending] = useState(false);
  const [prepared, setPrepared] = useState(false);
  const [error, setError] = useState('');
  const activeRequest = useRef<AbortController | null>(null);
  useEffect(() => () => activeRequest.current?.abort(), []);

  async function download(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (activeRequest.current) return;
    setPrepared(false);
    setError('');
    const fields = new FormData(event.currentTarget);
    const evidence = formText(fields, 'evidence').trim();
    if (!evidence) {
      setError('请填写证据说明。');
      return;
    }
    const receiptText = formText(fields, 'receipt').trim();
    if (!receiptText && cancellation && outcome === 'confirmed') {
      setError('确认原取消请求时，请粘贴原渠道回执 JSON。');
      return;
    }
    let receipt: object | undefined;
    if (receiptText) {
      try {
        const parsed: unknown = JSON.parse(receiptText);
        if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
          throw new Error('Expected a JSON object');
        }
        receipt = parsed;
      } catch {
        setError('原渠道回执须为有效的 JSON 对象。');
        return;
      }
    }

    const controller = new AbortController();
    activeRequest.current = controller;
    setPending(true);
    try {
      const entry: EvidenceEntry = { seq, request: requestId, outcome, evidence, receipt };
      const result = await request<[EvidenceEntry]>(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ watermark, ...entry }),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      downloadRecoveryEvidence(result, `recovery-evidence-${watermark}-${seq}.json`);
      setPrepared(true);
    } catch (failure) {
      if (!controller.signal.aborted) {
        if (failure instanceof ApiError && failure.status === 422 && failure.message.includes('[object Object]')) {
          setError('证据内容不符合要求，请检查填写内容。');
        } else if (failure instanceof ApiError && (failure.status < 500 || failure.status === 503)) {
          setError(failure.message);
        } else {
          setError('暂时无法准备证据，请重试。');
        }
      }
    } finally {
      activeRequest.current = null;
      if (!controller.signal.aborted) setPending(false);
    }
  }

  const receiptRequired = cancellation && outcome === 'confirmed';
  return <details>
    <summary>准备原请求证据</summary>
    <form onSubmit={download} onChange={() => { setPrepared(false); setError(''); }}>
      <fieldset disabled={pending}>
        <legend>对账证据</legend>
        <p><label>原请求结论{' '}
          <select value={outcome} onChange={event => setOutcome(event.target.value === 'not_sent' ? 'not_sent' : 'confirmed')}>
            <option value="confirmed">原渠道已确认</option>
            <option value="not_sent">已核实未发出</option>
          </select>
        </label></p>
        <p><label>证据说明（必填）<br/><textarea name="evidence" rows={3} required/></label></p>
        <p><label>原渠道回执 JSON{receiptRequired ? '（必填）' : '（选填）'}<br/>
          <textarea name="receipt" rows={4} required={receiptRequired}/>
        </label></p>
        <button type="submit" className="btn btn-sm">{pending ? '正在准备证据…' : '下载对账证据 JSON'}</button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {prepared && <p role="status">证据已准备，供管理员核对后使用恢复命令提交。</p>}
    </form>
  </details>;
}
