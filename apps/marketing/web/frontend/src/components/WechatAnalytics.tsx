import { useState } from 'react'
import type { AccountAnalytics, AnalyticsArticle, WechatCount, WechatPeriod, WechatWindow } from '../lib/api'
import './WechatAnalytics.css'

const windows = [['day', '昨日'], ['week', '7 日'], ['month', '30 日'], ['year', '365 日']] as const
const labels = { read_uv: '阅读人数', share_uv: '分享人数', read_pv: '阅读次数', share_pv: '分享次数' }
const number = (n?: number | null) => n == null ? '缺数据' : n.toLocaleString('zh-CN')

function Articles({ articles, period }: { articles: AnalyticsArticle[]; period: WechatPeriod }) {
  return <ol className="wx-articles">{articles.map((article, index) => {
    const day = article.publishedOn
    const hint = !day ? '未提供发表日期' : day > period.end ? '窗口结束后发表，窗口内无该文数据'
      : day > period.start ? '窗口内发表，发表前的日期不适用' : ''
    const title = article.title || '未提供标题'
    const id = article.articleId || (article.messageId && article.index ? article.messageId + '-' + article.index : '')
    return <li key={index}>
      {/^https?:\/\//i.test(article.url) ? <a href={article.url} target="_blank" rel="noreferrer">{title} ↗</a> : title}
      <p>{[day, hint].filter(Boolean).join(' · ')}</p>
      <div>{article.stat || '未提供列表计数'}</div>
      {id&&<details><summary>文章编号</summary>{id}</details>}
    </li>
  })}</ol>
}

function Days({ data, period, fields }: { data: AccountAnalytics; period: WechatPeriod; fields: WechatCount[] }) {
  const byDate = new Map(data.daily?.map(row => [row.date, row]))
  const start = Date.parse(period.start + 'T00:00:00Z')
  return <div className="wx-days">
    <table className="insight-table" aria-label="北京时间每日账号合计">
      <thead><tr><th>日期</th>{fields.map(field => <th key={field}>{labels[field]}</th>)}</tr></thead>
      <tbody>{Array.from({ length: period.days }, (_, i) => {
        const date = new Date(start + i * 86400000).toISOString().slice(0, 10)
        return <tr key={date}><th scope="row">{date}</th>
          {fields.map(field => <td key={field}>{number(byDate.get(date)?.[field])}</td>)}
        </tr>
      })}</tbody>
    </table>
  </div>
}

export default function WechatAnalytics({ data }: { data: AccountAnalytics }) {
  const [selected, select] = useState<WechatWindow>('week')
  const [showDays, setShowDays] = useState(false)
  const period = data.periods?.[selected]
  const metrics = data.period_metrics?.[selected]?.filter(m => m.key !== 'days')
  if (!period || !metrics || !Array.isArray(data.daily)) return <p role="status">
    这份公众号快照未标明自然日和统计范围，暂不展示计数。请刷新公众号数据。
  </p>
  const baseline = data.growth?.[selected]
  const previous = data.growth?.last
  return <section className="insight wx-analytics" aria-label="公众号统计">
    <h4>{data.nickname || data.name}</h4>
    {data.warning && <p role="status">{data.warning}</p>}
    <p>粉丝 {number(data.followers)} · 已发表记录 {number(data.posts)}
      {data.fetched_at ? ' · 采集于 ' + new Date(data.fetched_at * 1000).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) : ''}
    </p>
    <div className="insight-windows" role="group" aria-label="公众号统计天数">
      {windows.map(([key, label]) => <button key={key} type="button" aria-pressed={selected === key}
        onClick={() => select(key)}>{label}</button>)}
    </div>
    <div aria-live="polite">
      <h4>全账号 · {period.start}{period.days > 1 && ' 至 ' + period.end}</h4>
      <p>北京时间 · 已结束的自然日 · 有数据 {period.observed} / {period.days} 天</p>
      {!period.complete && <p className="wx-incomplete">窗口数据不完整。缺失项不计为 0，只列出有记录的日期小计。</p>}
      <dl className="wx-counts">{metrics.map(m => <div key={m.key}>
        <dt>{m.label}</dt>
        <dd>{number(m.value)}</dd>
        {m.value == null && m.subtotal != null && <dd>{m.observed} 天小计 {number(m.subtotal)}</dd>}
      </div>)}</dl>
      {period.days > 1 && <p>人日为每日人数之和。同一人连续两天阅读，计 2 人日。</p>}
    </div>
    <details onToggle={e => setShowDays(e.currentTarget.open)}>
      <summary>逐日核对账号数据</summary>
      {showDays && <Days data={data} period={period} fields={metrics.flatMap(m => m.key === 'days' ? [] : [m.key])}/>}
    </details>
    <details>
      <summary>粉丝变化与发表记录</summary>
      {([['较上次', previous], ['较 ' + period.days + ' 天前', baseline]] as const).map(([key, snapshot]) => {
        return <p key={key}>{key} · {snapshot?.followers == null ? '缺少历史数据'
          : '相隔 ' + snapshot.since_days + ' 天，粉丝净变化 ' + number(snapshot.followers)}</p>
      })}
      {data.publish_metrics?.map(m => <p key={m.label}>{m.label} · {number(m.value)}</p>)}
    </details>
    <h4>文章明细 · 本次列表 {data.notes.length} 篇</h4>
    <p>累计值截至平台返回时点。切换天数只改变账号汇总，单篇计数沿用平台原口径。</p>
    <Articles articles={data.notes} period={period}/>
    {!!data.unmatched_articles?.length && <details>
      <summary>未配对的单篇数据 · {data.unmatched_articles.length} 条</summary>
      <p>文章编号、链接或发表日期无法唯一对应。请核对原文，未按标题合并。</p>
      <Articles articles={data.unmatched_articles} period={period}/>
    </details>}
  </section>
}
