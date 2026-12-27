import { useEffect, useRef, useState } from 'react'
import {
  mpLoginStatus, notifyAccountBindingChange, request, startMpLogin,
} from '../lib/api'
import type { OperatingAccount } from './OperatingAccounts'
import { cycleDialogFocus } from '../lib/navigationFocus'

type ViewState = {
  state: string
  message?: string
  qr?: string
  qrTs?: number
}

type BindingReceipt = OperatingAccount & { draftTargetsPending?: boolean }

type Props = {
  account: Pick<OperatingAccount, 'accountId' | 'displayName' | 'bindingGeneration'>
  onBound: (account: BindingReceipt) => void
  onClose: () => void
}

export default function WeChatBinding({ account, onBound, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const reportBound = useRef(onBound)
  useEffect(() => { reportBound.current = onBound }, [onBound])
  const [attempt, setAttempt] = useState(0)
  const [view, setView] = useState<ViewState>({ state: 'starting', message: '正在准备二维码…' })

  useEffect(() => {
    const current = dialog.current
    current?.showModal()
    return () => current?.close()
  }, [])

  useEffect(() => {
    let live = true
    let polling = false
    let binding = false
    let timer: ReturnType<typeof setInterval> | undefined

    async function bind() {
      if (binding) return
      binding = true
      setView({ state: 'verifying', message: '正在核对公众号身份并完成绑定…' })
      try {
        const commandId = crypto.randomUUID()
        const bound = await request<BindingReceipt>(`/api/operating-accounts/${account.accountId}/wechat-binding`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ commandId }),
        })
        if (!live) return
        if (bound.accountId !== account.accountId || !bound.bound || !Number.isInteger(bound.bindingGeneration) ||
            bound.bindingGeneration !== (account.bindingGeneration ?? 0) + 1) {
          throw Error('扫码结果与所选公众号不一致，请重新核对。')
        }
        notifyAccountBindingChange(account.accountId, commandId)
        setView(bound.draftTargetsPending
          ? { state: 'pending', message: '已登记绑定，平台本人身份仍待核实。请核对授权和原草稿归属。' }
          : { state: 'success', message: '公众号已绑定，可在本机保存草稿。' })
        reportBound.current(bound)
      } catch (error) {
        if (live) setView({ state: 'error', message: error instanceof Error ? error.message : '绑定失败，请重试' })
      }
    }

    async function poll() {
      if (polling || binding) return
      polling = true
      try {
        const next = await mpLoginStatus('wechat-oa')
        if (!live) return
        if (next.state === 'success') {
          if (timer) clearInterval(timer)
          await bind()
          return
        }
        setView(next)
        if (next.state === 'error' || next.state === 'expired') {
          if (timer) clearInterval(timer)
        }
      } catch (error) {
        if (live) setView({ state: 'error', message: error instanceof Error ? error.message : '登录状态读取失败' })
        if (timer) clearInterval(timer)
      } finally {
        polling = false
      }
    }

    async function start() {
      try {
        const initial = await startMpLogin('wechat-oa')
        if (!live) return
        if (initial.state === 'success') {
          await bind()
          return
        }
        setView(initial)
        timer = setInterval(poll, 1000)
      } catch (error) {
        if (live) setView({ state: 'error', message: error instanceof Error ? error.message : '无法启动扫码登录' })
      }
    }

    void start()
    return () => {
      live = false
      if (timer) clearInterval(timer)
    }
  }, [account.accountId, account.bindingGeneration, attempt])

  return <dialog ref={dialog} className="account-dialog ac-new" aria-label={`扫码绑定 ${account.displayName}`}
    onKeyDown={cycleDialogFocus} onCancel={(event) => { event.preventDefault(); onClose() }}>
    <h2>扫码绑定「{account.displayName}」</h2>
    <p>使用公众号管理员微信扫码。确认身份后自动完成绑定，只开通身份核对和公众号草稿权限。</p>
    <div role={view.state === 'error' ? 'alert' : 'status'}>
      <p>{view.message || (view.state === 'qr_ready' ? '请使用微信扫码' : view.state === 'expired'
        ? '二维码已失效，请重新获取。' : view.state === 'error' ? '未能完成登录，请核对账号后重试。' : '正在核对登录状态…')}</p>
      {view.state === 'qr_ready' && view.qr && <img className="qr-img" src={`/api/accounts/wechat-oa/mp-login/qr?v=${view.qrTs || attempt}`} alt="公众号绑定二维码" />}
      {view.state === 'starting' || view.state === 'verifying' || view.state === 'scanned' ? <p>正在等待平台确认…</p> : null}
      {view.state === 'success' && <p>绑定完成，可继续创建和审核公众号稿件。</p>}
    </div>
    <div className="sm-actions">
      {view.state === 'error' || view.state === 'expired' ? <button className="sm-btn" onClick={() => {
        setView({ state: 'starting', message: '正在重新准备二维码…' })
        setAttempt(value => value + 1)
      }}>重新获取二维码</button> : null}
      <button className="sm-btn sm-btn--primary" onClick={() => onClose()}>
        {view.state === 'success' ? '完成' : '关闭'}
      </button>
    </div>
  </dialog>
}
