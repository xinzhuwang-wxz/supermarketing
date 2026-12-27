import { useState } from 'react'
import { request } from '../lib/api'
import type { GenerationResult } from '../lib/generationContract'
import RequirementsCheck from './RequirementsCheck'

export default function PackageTrial({ account, version }: { account: string; version: number }) {
  const [sample, setSample] = useState('')
  const [result, setResult] = useState<GenerationResult>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function trial() {
    setBusy(true)
    setError('')
    setResult(undefined)
    try {
      const data = await request<GenerationResult>('/api/operating-accounts/' + account + '/package/trial', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version, sample }),
      })
      if (data.generationContract?.accountId !== account || data.generationContract.packageVersion !== version)
        throw Error('账号或版本变化，请重新核对')
      setResult(data)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '检查失败，请重试')
    } finally { setBusy(false) }
  }
  return <details>
    <summary>检查样稿 · v{version}</summary>
    <p>在本机检查所选版本和技能要求。仅提供正文时，图片、文件等仍显示缺件。样稿不入库，结果不代替独立审校。</p>
    <label>样稿正文<textarea maxLength={20000} rows={4} disabled={busy} value={sample}
      onChange={(e) => { setSample(e.target.value); setResult(undefined); setError('') }}/></label>
    <button className="sm-btn sm-btn--primary" type="button" onClick={trial} disabled={!sample.trim() || busy}>
      {busy ? '检查中…' : '检查样稿'}</button>
    {error && <p role="alert">{error}</p>}
    {result && <RequirementsCheck {...result} label={'样稿检查 v' + version} defaultOpen />}
  </details>
}
