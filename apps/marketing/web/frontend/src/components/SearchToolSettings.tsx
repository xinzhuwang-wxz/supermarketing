import { useEffect, useRef, useState } from 'react';
import { ApiError, request } from '../lib/api';

interface SearchToolSelection {
  provider: string | null;
  source: 'configuration' | 'environment' | 'automatic';
  state: 'selected' | 'missing' | 'unavailable' | 'ambiguous' | 'error';
  billing: 'auto' | 'account' | 'api-key' | null;
  deploymentOverride: boolean;
}

type SearchToolsResponse = { runtime: string } & (
  | { status: 'ok'; search: SearchToolSelection; fetch: SearchToolSelection }
  | { status: 'unavailable' | 'unsupported' }
);

type Capability = 'search' | 'fetch';
type ProviderChoices = { providers: string[]; override: string | null };
type ProviderOptions = { writable: false } | ({ writable: true; revision: number } & Record<Capability, ProviderChoices>);
const optionsPath = '/api/settings/search-tools/options';

const stateLabels: Record<SearchToolSelection['state'], string> = {
  selected: '已选定',
  missing: '所配置的供应商未载入',
  unavailable: '当前不可用',
  ambiguous: '存在多个候选',
  error: '配置读取失败',
};

const sourceLabels: Record<SearchToolSelection['source'], string> = {
  configuration: 'DSH 配置',
  environment: '环境变量',
  automatic: '自动选择',
};

const billingLabels: Record<NonNullable<SearchToolSelection['billing']>, string> = {
  auto: '自动',
  account: '账户',
  'api-key': 'API 密钥',
};

function SearchToolStatus({
  title, selection, choices, saving, onSave, draft, onDraft,
}: {
  draft?: string;
  onDraft: (draft: string) => void;
  title: string;
  selection: SearchToolSelection;
  choices?: ProviderChoices;
  saving: boolean;
  onSave: (provider: string | null) => void;
}) {
  return (
    <section className="panel" aria-label={title}>
      <div className="panel-top">
        <strong>{title}</strong>
        <span className={`pill ${selection.state === 'selected' ? 'ok' : 'off'}`}>
          <span className="dot" />
          {stateLabels[selection.state]}
        </span>
      </div>
      <dl>
        <dt>供应商</dt>
        <dd>{selection.provider || '未选定'}</dd>
        <dt>配置来源</dt>
        <dd>{sourceLabels[selection.source]}</dd>
        {selection.billing && (
          <>
            <dt>计费模式</dt>
            <dd>{billingLabels[selection.billing]}</dd>
          </>
        )}
        {selection.deploymentOverride && (
          <>
            <dt>部署覆盖</dt>
            <dd>已启用</dd>
          </>
        )}
      </dl>
      {choices && (
        <form onSubmit={event => {
          event.preventDefault();
          const value = new FormData(event.currentTarget).get('provider');
          onSave(typeof value === 'string' && value !== '' ? value : null);
        }}>
          <label>
            {title}供应商覆盖
            <select name="provider" value={draft ?? choices.override ?? ''} onChange={e => onDraft(e.target.value)} disabled={saving}>
              <option value="">恢复当前部署默认</option>
              {choices.providers.map(id => <option key={id} value={id}>{id}</option>)}
            </select>
          </label>
          <button type="submit" className="btn btn-sm" disabled={saving}>保存{title}供应商</button>
        </form>
      )}
    </section>
  );
}

export default function SearchToolSettings({ onDirty, onBusy }: {
  onDirty: (dirty: boolean) => void;
  onBusy: (busy: boolean) => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [result, setResult] = useState<SearchToolsResponse | null>(null);
  const [options, setOptions] = useState<ProviderOptions | null>(null);
  const [saveNotice, setSaveNotice] = useState('');
  const [saving, setSaving] = useState(false);
  const [drafts, setDrafts] = useState<Partial<Record<Capability, string>>>({});
  const dirty = Object.keys(drafts).length > 0;
  useEffect(() => { onDirty(dirty); }, [dirty, onDirty]);
  useEffect(() => { onBusy(saving); }, [saving, onBusy]);
  const writeInFlight = useRef(false);

  function reload() {
    setLoading(true);
    setRefresh(count => count + 1);
  }

  useEffect(() => {
    const controller = new AbortController();
    const init = { signal: controller.signal };
    void Promise.all([
      request<SearchToolsResponse>('/api/settings/search-tools', init).catch(() => null),
      request<ProviderOptions>(optionsPath, init).catch(() => null),
    ])
      .then(([status, providerOptions]) => {
        if (controller.signal.aborted) return;
        setResult(status);
        setOptions(providerOptions);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [refresh]);

  async function save(kind: Capability, provider: string | null) {
    if (!options?.writable || writeInFlight.current) return;
    writeInFlight.current = true;
    setSaving(true);
    setSaveNotice('');
    try {
      await request(optionsPath, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, provider, expectedRevision: options.revision }),
      });
      setDrafts(({ [kind]: _saved, ...other }) => other);
      setSaveNotice('配置已保存，请核对当前运行时选择。');
    } catch (error) {
      setSaveNotice(error instanceof ApiError ? error.message : '保存结果未确认，请核对当前配置。');
    } finally {
      reload();
      setSaving(false);
      writeInFlight.current = false;
    }
  }

  function draftProps(kind: Capability) {
    return {
      draft: drafts[kind],
      onDraft: (value: string) => {
        setSaveNotice('');
        setDrafts(previous => {
          const next = { ...previous, [kind]: value };
          if (options?.writable && value === (options[kind].override ?? '')) delete next[kind];
          return next;
        });
      },
    };
  }
  const retry = !loading && (!result || result.status === 'unavailable');

  return (
    <section className="st-sec active" aria-label="检索与网页读取">
      <div className="panel-top">
        <span className="spacer" />
        <button
          type="button"
          className="btn btn-sm"
          onClick={reload}
          disabled={loading || saving}
        >
          {loading ? '正在读取配置…' : retry ? '重试读取配置' : '刷新检索配置'}
        </button>
      </div>
      <p className="foot-note">显示当前项目的运行时配置。供应商已选定仅表示配置已解析，实际连通性和凭据需通过有授权的检索任务验证。</p>
      {saveNotice && <p role="status">{saveNotice}</p>}
      <div aria-live="polite" aria-busy={loading}>
        {loading ? <p className="foot-note">正在读取检索与网页读取配置。</p>
          : !result || result.status === 'unavailable' ? (
            <p className="env-error">暂时无法读取检索配置，请稍后重试。</p>
          ) : result.status === 'unsupported' ? (
            <p className="foot-note">当前运行时暂不提供检索与网页读取配置状态。</p>
          ) : result.status === 'ok' && (
            <>
              {!options?.writable && <p className="foot-note">当前无法编辑检索供应商。请核对 DSH 部署权限，或刷新后重试。</p>}
              <SearchToolStatus key={'search-' + refresh} title="网页搜索" selection={result.search}
                {...draftProps('search')} choices={options?.writable ? options.search : undefined} saving={saving}
                onSave={provider => void save('search', provider)} />
              <SearchToolStatus key={'fetch-' + refresh} title="网页读取" selection={result.fetch}
                {...draftProps('fetch')} choices={options?.writable ? options.fetch : undefined} saving={saving}
                onSave={provider => void save('fetch', provider)} />
            </>
          )}
      </div>
    </section>
  );
}
