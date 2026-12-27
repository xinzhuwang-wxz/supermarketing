import { useCallback, useEffect, useRef, useState } from 'react';
import { request } from '../lib/api';
import type { OperatingAccount } from './OperatingAccounts';
import { IconRefresh } from './icons';
import './SourceAccounts.css';

export type AnalyticsScope = Pick<OperatingAccount, 'accountId' | 'bindingGeneration'>;
export type Readiness = {
  mode: 'simulation' | 'live' | null;
  accountId: string;
  generation: number;
  status: 'ready' | 'blocked';
  reason: string;
};

type Props = AnalyticsScope & { autoCheck?: boolean; onChecked?: (value: Readiness | null) => void };

export default function AnalyticsReadiness({ accountId, bindingGeneration, autoCheck, onChecked }: Props) {
  const [result, setResult] = useState<Readiness | null>(null);
  const [checking, setChecking] = useState(!!autoCheck);
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);

  const check = useCallback(() => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    const { signal } = controller;
    request<Readiness>(
      `/api/operating-accounts/${accountId}/analytics-readiness?generation=${bindingGeneration}`,
      { signal },
    ).then(result => {
      if (signal.aborted) return;
      if (result.accountId !== accountId || result.generation !== bindingGeneration) {
        throw new Error('读取条件与当前账号或绑定代次不一致，请重试');
      }
      setResult(result);
      onChecked?.(result);
    }).catch(cause => {
      if (!signal.aborted) setError(cause instanceof Error ? cause.message : String(cause));
    }).finally(() => {
      if (!signal.aborted) {
        pending.current = null;
        setChecking(false);
      }
    });
  }, [accountId, bindingGeneration, onChecked]);

  useEffect(() => {
    if (autoCheck) check();
    return () => pending.current?.abort();
  }, [check, autoCheck]);

  const ready = result?.status === 'ready';
  return <div className="acct-tools acct-readiness">
    <div className="acct-check">
      <div role="status">
        {checking ? '正在检查本号读取条件…' : result ? <>
          <span className="acct-state" data-tone={ready ? 'good' : 'warn'}>
            {ready ? '读取条件已具备' : '读取条件未满足'}
          </span>
          {result.mode && <span>{result.mode === 'simulation' ? '本地演练' : '真实平台'}</span>}
          <p>{result.reason}</p>
          {!onChecked && ready && <p>前往<a href="#/dashboard/content">内容创作</a>，展开「账号与数据」读取本号统计快照。</p>}
        </> : error ? <p role="alert">读取条件检查失败 · {error}，请重新检查</p>
          : <p>核对本机授权和读取入口。检查不会采集平台统计。</p>}
      </div>
      <button type="button" className="sm-btn" disabled={checking} onClick={() => {
          setChecking(true);
          setResult(null);
          onChecked?.(null);
          setError('');
          check();
        }}>
        <IconRefresh size={15}/>检查本号读取条件
      </button>
    </div>
  </div>;
}
