import type { Facets, Overview } from '../lib/accountOverview'

const labels = { platform: '平台', brand: '品牌', group: '分组' }

export function AccountFilters({ values, options, platformName, onChange, disabled }: {
  values: Facets
  options: Record<keyof Facets, string[]>
  platformName: (id: string) => string
  onChange: (values: Facets) => void
  disabled?: boolean
}) {
  return <>{(Object.keys(labels) as (keyof Facets)[]).map(key =>
    <select key={key} className="sm-field" aria-label={'按' + labels[key] + '筛选账号'} value={values[key]}
      disabled={disabled} onChange={e => onChange({ ...values, [key]: e.target.value })}>
      <option value="">全部{labels[key]}</option>
      {[...new Set([...options[key], values[key]])].filter(Boolean).map(option =>
        <option key={option} value={option}>{key === 'platform' ? platformName(option) : option}</option>)}
    </select>)}</>
}

export function AccountOverview({ info, remember }: { info?: Overview; remember: () => void }) {
  return <div className="ac-overview">
    {info ? <details>
      <summary>账号包 v{info.version}{info.deliveryMode && ' · ' + info.deliveryMode}</summary>
      {info && <dl>
        <div><dt>品牌与分组</dt><dd>{info.brand || '未设品牌'} · {info.group || '未分组'}</dd></div>
        <div><dt>长期目标</dt><dd>{info.goal || '未填写'}</dd></div>
        <div><dt>受众</dt><dd>{info.audience || '未填写'}</dd></div>
        <div><dt>主要规则</dt><dd>{info.rules?.length ? info.rules.map((rule, i) => <div key={i}>{i + 1}. {rule}</div>) : '未填写'}</dd></div>
        <div><dt>反馈偏好</dt><dd>{info.feedbackMode || '未设置'}</dd></div>
      </dl>}
    </details> : <span>尚未启用账号包</span>}
    <a href="#/profile?package=account" aria-label="编辑账号包、商品与策略" onClick={remember}>编辑账号包</a>
  </div>
}
