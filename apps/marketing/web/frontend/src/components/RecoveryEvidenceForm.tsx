import RecoveryEvidenceFile from './RecoveryEvidenceFile'
import { formText } from '../lib/inputText'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, request } from '../lib/api'
import { downloadRecoveryEvidence } from '../lib/recoveryEvidence'

type Outcome = 'confirmed' | 'not_sent'
type EvidenceEntry = {
  seq: number
  request: string
  outcome: Outcome
  evidence: string
  receipt?: object
}

export default function RecoveryEvidenceForm({ endpoint, watermark, seq, requestId, cancellation }: {
  endpoint: string
  watermark: number
  seq: number
  requestId: string
  cancellation: boolean
}) {
  const [outcome, setOutcome] = useState<Outcome | ''>('')
  const [paste, setPaste] = useState(false)
  const [pending, setPending] = useState(false)
  const [prepared, setPrepared] = useState('')
  const [error, setError] = useState('')
  const activeRequest = useRef<AbortController | null>(null)
  useEffect(() => () => activeRequest.current?.abort(), [])

  async function download(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (activeRequest.current || !outcome) return
    setPrepared('')
    setError('')
    const fields = new FormData(event.currentTarget)
    const evidence = formText(fields, 'evidence').trim()
    if (!evidence) {
      setError('请填写证据说明。')
      return
    }
    const controller = new AbortController()
    activeRequest.current = controller
    setPending(true)
    try {
      const file = fields.get('file')
      let receiptText = formText(fields, 'receipt').trim()
      if (file instanceof File && file.name) {
        if (file.size > 2 * 1024 * 1024) {
          setError('文件过大，请选择渠道导出的单条回执。')
          return
        }
        receiptText = (await file.text()).trim()
        if (controller.signal.aborted) return
      }
      if (!receiptText && (receiptRequired || paste || (file instanceof File && file.name))) {
        setError('缺少原回执。请从渠道记录导出这次操作的回执，或粘贴原文。')
        return
      }
      let receipt: object | undefined
      if (receiptText) {
        try {
          const parsed: unknown = JSON.parse(receiptText, (_, value) => {
            if (typeof value === 'number' && (!Number.isFinite(value) || Math.abs(value) > Number.MAX_SAFE_INTEGER)) {
              throw new RangeError()
            }
            return value
          })
          if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed) || !Object.keys(parsed).length) {
            throw new SyntaxError()
          }
          receipt = parsed
        } catch {
          setError('无法完整读取回执，请选择渠道导出的单条 JSON 原件。已下载的对账文件请在合并入口使用。')
          return
        }
      }
      const entry: EvidenceEntry = { seq, request: requestId, outcome, evidence, receipt }
      const result = await request<[EvidenceEntry]>(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ watermark, ...entry }),
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      downloadRecoveryEvidence(result, `recovery-evidence-${watermark}-${seq}.json`)
      const answer = result[0].receipt
      const status = answer && 'status' in answer ? answer.status : null
      setPrepared(receiptRequired && status === 'original_not_found' ? '平台未找到原作业，停止结果待查'
        : receiptRequired && status === 'request_received' ? '平台已收到取消申请，停止结果待查' : conclusion)
    } catch (failure) {
      if (!controller.signal.aborted) {
        if (failure instanceof ApiError && failure.status === 422 && failure.message.includes('匹配的回执')) {
          setError('回执与本次操作不符或内容不完整。请核对账号与操作编号，重新选择原件。')
        } else if (failure instanceof ApiError && (failure.status < 500 || failure.status === 503)) {
          setError(failure.status === 409 ? '恢复记录已变化，请刷新渠道记录后重新核对。'
            : failure.message.includes('[object Object]') ? '请检查核查依据和回执格式。' : failure.message)
        } else {
          setError('暂时无法准备证据，请重试。')
        }
      }
    } finally {
      activeRequest.current = null
      if (!controller.signal.aborted) setPending(false)
    }
  }

  const receiptRequired = cancellation && outcome === 'confirmed'
  const confirmation = cancellation ? '已取得取消申请的回执' : '原渠道已确认'
  const conclusion = outcome === 'confirmed' ? confirmation : '已核实未发出'
  return <details className="recovery-evidence">
    <summary>准备原请求证据</summary>
    <form onSubmit={download} onChange={() => { setPrepared(''); setError('') }}>
      <fieldset disabled={pending}>
        <label>核查结果
          <select className="sm-field" value={outcome} onChange={event => {
            const next = event.target.value
            setOutcome(next === 'confirmed' || next === 'not_sent' ? next : '')
            setPaste(false)
          }}>
            <option value="">尚未查清</option>
            <option value="confirmed">{confirmation}</option>
            <option value="not_sent">已核实未发出</option>
          </select>
        </label>
        {!outcome ? <p>请到原渠道查找这次操作。查不到记录时请保持待核，联系管理员，避免重复提交。</p> :
          <div key={outcome} className="recovery-inputs">
            {receiptRequired && <p>取消回执只记录平台的答复。是否已停止，请另行向平台核实。</p>}
            <label>核查依据（必填）
              <textarea className="sm-field" name="evidence" rows={3} required maxLength={4000}
                placeholder="写明核查时间、查看的记录和实际结果"/>
            </label>
            {(!cancellation || receiptRequired) && <div className="recovery-source">
              <label>渠道原回执{receiptRequired ? '（必填）' : '（选填）'}
                {paste
                  ? <textarea className="sm-field" name="receipt" rows={4} placeholder="粘贴单条回执的完整 JSON 原文"/>
                  : <RecoveryEvidenceFile/>}
              </label>
              <button type="button" className="sm-btn sm-btn--ghost" onClick={() => {
                setPaste(!paste)
                setPrepared('')
                setError('')
              }}>{paste ? '改用原文件' : '高级 · 粘贴原文'}</button>
            </div>}
            <button type="submit" className="sm-btn sm-btn--primary">
              {pending ? '正在核对…' : prepared ? '重新下载对账文件' : '核对并下载对账文件'}
            </button>
          </div>}
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {prepared && <p role="status">已生成对账文件 · {prepared}。请交给管理员审核，发布仍暂停。</p>}
    </form>
  </details>
}
