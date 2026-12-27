// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useState, useEffect, useCallback, useRef } from 'react'
import {
  fetchAccounts, startLogin, loginStatus, authQrUrl, request as readAccountApi,
  accountWhoami, logoutAccount, submitLoginSms, ApiError,
  saveCredentials, getCredentials, startMpLogin, mpLoginStatus,
} from '../lib/api'
import { cancelWechatLoginReturn, completeWechatLoginReturn, consumeWechatLoginRequest } from '../lib/wechatLoginReturn'
import type { AccountItem, AccountWhoami, LoginAttempt } from '../lib/api'
import { getWhoamiCache, setWhoamiCache, verifyStale } from '../lib/whoami'
import SourceAccounts from './SourceAccounts'
import OperatingAccounts, { type OperatingSelection } from './OperatingAccounts'
import DispatchCutover from './DispatchCutover'
import AnalyticsReadiness, { type AnalyticsScope } from './AnalyticsReadiness'
import ZhihuArticleComments from './ZhihuArticleComments'
import AccountDirectory, { VerificationTime, PlatformMark } from './AccountDirectory'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { IconRefresh } from './icons'

type QRState = LoginAttempt & {
  platform: string
  name: string
  state: string       // starting | qr_ready | success | expired | error | unknown
  message: string
  qr: string          // outputs 相对路径
  qrTs?: number       // 二维码文件 mtime，作 img 缓存键：码刷新一次就变，避免看到过期旧码
}

const STATE_LABEL: Record<string, string> = {
  starting: '启动中…',
  qr_ready: '请扫码',
  scanned: '扫码成功',
  sms_required: '需短信验证',
  verifying: '验证中…',
  window_login: '请在浏览器窗口登录',
  success: '登录成功',
  expired: '二维码已过期',
  error: '登录出错',
  unknown: '等待中…',
  unverified: '身份待核实',
}

/** 头像：有 URL 就显示图（加载失败退回首字），否则显示昵称/平台名首字。 */
function Avatar({ url, name }: { url?: string; name: string }) {
  const [broken, setBroken] = useState('')
  const initial = (name || '?').trim().charAt(0)
  if (url && broken !== url) {
    return <img className="account-avatar" src={url} alt={name}
      referrerPolicy="no-referrer" onError={() => setBroken(url)} />
  }
  return <div className="account-avatar account-avatar-fallback">{initial}</div>
}

export default function AccountsPage({ analyticsTarget, onAnalyticsTargetHandled, matrix }: {
  matrix?: boolean
  analyticsTarget?: AnalyticsScope
  onAnalyticsTargetHandled: () => void
}) {
  const [selection, setSelection] = useState<OperatingSelection | null | undefined>(undefined)
  const active = selection?.account
  const binding = selection?.binding
  const hasPlatformIdentity = binding?.state === 'authentication' && binding.actions.includes('identity')
  const scope = active && active.accountId + ':' + active.bindingGeneration
  return <div className="accounts-page">
      <OperatingAccounts matrix={!!matrix && !analyticsTarget} onSelection={setSelection}
        analyticsTarget={analyticsTarget} onAnalyticsTargetHandled={onAnalyticsTargetHandled}
        sources={onManage => <SourceAccounts key={active?.accountId ?? 'none'} onManage={onManage} />}
        analytics={active && binding && <>
          <h3 id="account-statistics-readiness">当前经营账号统计读取条件</h3>
          <p>绑定代次 {active.bindingGeneration}</p>
          <AnalyticsReadiness key={scope} {...active} />
          {active.platform === 'zhihu' && <ZhihuArticleComments key={'comments:' + scope}
            accountId={active.accountId} generation={active.bindingGeneration}
            allowed={binding.state === 'authentication' && binding.actions.includes('comment_read')} />}
        </>}
        migration={active && <DispatchCutover key={scope} account={active} />}
        sessions={id => selection === null && <AccountCards key={'legacy:' + id} initialPlatform={id} prefix="/api" />}
        connection={active && hasPlatformIdentity && <AccountCards key={scope + ':' + binding.actions.join(',')}
          prefix={'/api/operating-accounts/' + active.accountId + '/auth/' + active.bindingGeneration}
          actions={binding.actions} operatingName={active.displayName} />} />
  </div>
}

type MpEnvironment = {
  browser: 'installed' | 'missing' | 'unavailable'
  state: string
  configuredDirectory: boolean
  identityRecorded: boolean
  launchFailed?: boolean
}

function AccountCards({ prefix, actions, operatingName, initialPlatform = '' }: {
  prefix: string; actions?: string[]; operatingName?: string; initialPlatform?: string
}) {
  const scoped = prefix !== '/api'
  const canIdentify = !scoped || actions?.includes('identity')
  const canLogin = !scoped || actions?.includes('login')
  const canLogout = !scoped || actions?.includes('logout')
  const canManageCredentials = !scoped || actions?.includes('credentials')
  const [focused, setFocused] = useState(initialPlatform)
  const [detailOpen, setDetailOpen] = useState(Boolean(initialPlatform))
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [mp, setMp] = useState<MpEnvironment | null>(null)
  const [mpChecking, setMpChecking] = useState(false)
  const mpPanel = useRef<HTMLDivElement>(null)
  const [focusMp, setFocusMp] = useState(0)
  const mpSequence = useRef(0)
  const [reading, setReading] = useState(true)
  const [accounts, setAccounts] = useState<AccountItem[]>([])
  const [err, setErr] = useState('')
  const [qr, setQr] = useState<QRState | null>(null)
  const [qrNonce, setQrNonce] = useState(0)   // 每次登录 +1，稳定缓存 key，避免每次轮询 img 闪烁
  const [terminalMsg, setTerminalMsg] = useState('')
  const [busy, setBusy] = useState('')
  const [logoutBusy, setLogoutBusy] = useState('')
  const [smsCode, setSmsCode] = useState('')
  const [smsBusy, setSmsBusy] = useState(false)
  const [smsErr, setSmsErr] = useState('')
  // whoami 结果缓存到 localStorage：打开页面秒显示昵称/头像，不必每次都起浏览器校验
  const [whoami, setWhoami] = useState<Record<string, AccountWhoami & { ts?: number } | 'loading'>>(() => {
    if (scoped) return {}
    const cached = { ...getWhoamiCache() }
    // A developer credential or a stale nickname is not proof of an MP browser session.
    delete cached['wechat-oa']
    return cached
  })
  const [whoamiErrors, setWhoamiErrors] = useState<Record<string, boolean>>({})
  // 凭证式登录（微信公众号 AppID/AppSecret）
  const [cred, setCred] = useState<{ platform: string; name: string } | null>(null)
  const [credForm, setCredForm] = useState({ appId: '', appSecret: '', author: '' })
  const [credBusy, setCredBusy] = useState(false)
  const [credMsg, setCredMsg] = useState('')
  const [credErr, setCredErr] = useState('')
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const aliveRef = useRef(true)
  const whoamiRequests = useRef<Record<string, number>>({})
  const qrRequest = useRef(0)

  useEffect(() => {
    aliveRef.current = true
    return () => { aliveRef.current = false; qrRequest.current += 1 }
  }, [])

  // 真校验某平台登录态 + 拉昵称/头像（后端起浏览器，数秒）；手动「校验账号」或登录成功后调
  const runWhoami = useCallback((platform: string, loginRequest?: number) => {
    if (!canIdentify) return
    if (scoped) setErr('')
    const sequence = (whoamiRequests.current[platform] || 0) + 1
    whoamiRequests.current[platform] = sequence
    setWhoamiErrors(errors => ({ ...errors, [platform]: false }))
    setWhoami(w => ({ ...w, [platform]: 'loading' }))
    accountWhoami(platform, true, prefix)
      .then((r) => {
        if (aliveRef.current && whoamiRequests.current[platform] === sequence) {
          setWhoamiErrors(errors => ({ ...errors, [platform]: false }))
          setWhoami(w => ({ ...w, [platform]: { ...r, ts: Date.now() } }))
          if (scoped && loginRequest === qrRequest.current) {
            setQr(prev => prev && ({ ...prev, state: r.loggedIn ? 'success' : 'unverified', qr: '',
              message: r.loggedIn ? '已核对当前登录账号与授权主体一致。' : '未确认平台本人身份，请重新登录。' }))
            if (platform === 'wechat-oa' && r.loggedIn) completeWechatLoginReturn(platform)
          }
          if (!scoped) setWhoamiCache(platform, r)
          setAccounts(list => list.map(account =>
            account.platform === platform ? { ...account, loggedIn: r.loggedIn } : account))
        }
      })
      .catch((error: unknown) => {
        if (aliveRef.current && whoamiRequests.current[platform] === sequence) {
          if (scoped) {
            const message = error instanceof ApiError && [403, 409, 502, 504].includes(error.status)
              ? error.message : '平台本人身份尚未核实，请检查连接并重试校验。'
            setErr(message)
            setAccounts(list => list.map(account => account.platform === platform ? { ...account, loggedIn: false } : account))
            if (loginRequest === qrRequest.current) setQr(prev => prev && ({ ...prev, state: 'unverified', qr: '', message }))
          }
          setWhoamiErrors(errors => ({ ...errors, [platform]: true }))
          setWhoami((previous) => {
            const updated = { ...previous }
            const cached = scoped ? undefined : getWhoamiCache()[platform]
            if (cached) updated[platform] = cached
            else delete updated[platform]
            return updated
          })
        }
      })
  }, [canIdentify, prefix, scoped])

  const inspectMp = useCallback(() => {
    const sequence = ++mpSequence.current
    setMpChecking(true)
    readAccountApi<MpEnvironment>(prefix + '/accounts/wechat-oa/mp-login/status?environment=true',
      { signal: AbortSignal.timeout(8000) })
      .then(status => {
        if (aliveRef.current && sequence === mpSequence.current) setMp(status)
      })
      .catch(() => {
        if (aliveRef.current && sequence === mpSequence.current) setMp(null)
      })
      .finally(() => {
        if (aliveRef.current && sequence === mpSequence.current) setMpChecking(false)
      })
  }, [prefix])

  useEffect(() => {
    if (!focusMp) return
    mpPanel.current?.scrollIntoView({ block: 'center' })
    mpPanel.current?.focus({ preventScroll: true })
  }, [focusMp])

  const listRequest = useRef(0)
  // 打开页面先读本地账号记录；已有连接才后台校验。未连接平台可由用户主动校验。
  const readList = useCallback(() => {
    if (!canIdentify) return
    const request = ++listRequest.current
    fetchAccounts(prefix)
      .then((list) => {
        if (!aliveRef.current || request !== listRequest.current) return
        setAccounts(list)
        if (list.some(item => item.backend === 'wechat-oa')) {
          inspectMp()
          // A navigation request can locate the card but cannot authorize browser startup.
          if (consumeWechatLoginRequest('wechat-oa')) {
            setFocused('wechat-oa')
            setDetailOpen(true)
            setQuery('')
            setFilter('all')
            setFocusMp(request)
          }
        } else {
          mpSequence.current++
          setMp(null)
          setMpChecking(false)
        }
        if (scoped) {
          setWhoami(previous => {
            const next = { ...previous }
            for (const item of list) {
              const prior = next[item.platform]
              if (prior && prior !== 'loading' && prior.loggedIn && !item.loggedIn) delete next[item.platform]
            }
            return next
          })
          return
        }
        const targets = list
          .filter(a => a.loggedIn && a.supported && a.backend !== 'biliup' && a.backend !== 'wechat-oa')
          .map(a => a.platform)
        for (const account of list) {
          const cached = getWhoamiCache()[account.platform]
          if (cached && cached.loggedIn !== account.loggedIn) {
            setWhoamiCache(account.platform, null)
            setWhoami((previous) => {
              const updated = { ...previous }
              delete updated[account.platform]
              return updated
            })
          }
        }
        const requestVersions = { ...whoamiRequests.current }
        verifyStale(targets, {
          alive: () => aliveRef.current && request === listRequest.current,
          onUpdate: (platform, r) => {
            if ((whoamiRequests.current[platform] || 0) !== (requestVersions[platform] || 0)) return
            setWhoamiErrors(errors => ({ ...errors, [platform]: false }))
            setWhoami(w => ({ ...w, [platform]: { ...r, ts: Date.now() } }))
            setAccounts(current => current.map(account =>
              account.platform === platform ? { ...account, loggedIn: r.loggedIn } : account))
          },
          onError: (platform) => {
            if ((whoamiRequests.current[platform] || 0) === (requestVersions[platform] || 0)) {
              setWhoamiErrors(errors => ({ ...errors, [platform]: true }))
            }
          },
        })
      })
      .catch((e: unknown) => {
        if (!aliveRef.current || request !== listRequest.current) return
        if (!scoped && e instanceof ApiError && e.status === 503) {
          setAccounts([])
          setWhoami({})
        }
        setErr(scoped ? '无法读取平台账号状态，请刷新经营账号确认授权。'
          : e instanceof TypeError ? '暂时无法连接本机服务，请稍后刷新。' : e instanceof Error ? e.message : '加载账号状态失败')
      })
      .finally(() => { if (aliveRef.current && request === listRequest.current) setReading(false) })
  }, [canIdentify, prefix, scoped, inspectMp])

  useEffect(() => { readList() }, [readList])
  const load = useCallback(() => {
    setReading(true)
    setErr('')
    readList()
  }, [readList])

  // 切回本标签页 / 窗口重新获得焦点时自动重拉账号态——登录/退出后即使漏了一次刷新，切回来也是最新的，
  // 用户无需手动刷新页面。（登录中弹着二维码时不打扰，避免打断轮询。）
  useEffect(() => {
    const refresh = () => { if (document.visibilityState === 'visible' && !pollRef.current) load() }
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      window.removeEventListener('focus', refresh)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [load])

  const stopPoll = useCallback(() => {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null }
  }, [])

  useEffect(() => () => stopPoll(), [stopPoll])

  const closeQr = useCallback(() => {
    qrRequest.current += 1
    cancelWechatLoginReturn()
    stopPoll()
    setQr(null)
    setBusy('')
    setSmsCode(''); setSmsErr(''); setSmsBusy(false)
    load()
  }, [stopPoll, load])

  const submitSms = useCallback(async () => {
    if (!canLogin || smsBusy || qr?.state !== 'sms_required') return
    if (!qr.attemptId || !qr.challengeId) { setSmsErr('登录验证已失效，请重新登录'); return }
    const code = smsCode.replace(/\D/g, '')
    if (code.length < 4) { setSmsErr('请输入手机收到的验证码'); return }
    const sequence = qrRequest.current
    const current = () => aliveRef.current && qrRequest.current === sequence
    setSmsBusy(true); setSmsErr('')
    try {
      await submitLoginSms(qr.platform, code, {
        attemptId: qr.attemptId, challengeId: qr.challengeId, bindingGeneration: qr.bindingGeneration ?? null,
      }, prefix)
      if (!current()) return
      setSmsCode('')
      setQr(prev => prev?.state === 'sms_required' && prev.challengeId === qr.challengeId
        ? { ...prev, state: 'verifying', message: '正在验证验证码…' } : prev)
    } catch (e) {
      if (!current()) return
      setSmsCode('')
      setSmsErr(e instanceof ApiError && e.status === 409 ? '验证已变化或正在处理，请等待最新状态后重新输入。'
        : scoped ? '提交验证码失败，请刷新经营账号确认授权后重试。'
        : e instanceof Error ? e.message : '提交验证码失败')
    } finally {
      if (current()) setSmsBusy(false)
    }
  }, [canLogin, qr, smsBusy, smsCode, prefix, scoped])

  // 凭证式（公众号）：打开 AppID/AppSecret 表单
  const openCred = useCallback((a: AccountItem) => {
    if (!canManageCredentials) return
    setCred({ platform: a.platform, name: a.name })
    setCredForm({ appId: '', appSecret: '', author: '' })
    setCredMsg(''); setCredErr('')
    getCredentials(a.platform, prefix)
      .then((c) => { if (aliveRef.current && c.configured) setCredMsg(`已配置：AppID ${c.appIdMasked}`) })
      .catch(() => { /* 未配置，忽略 */ })
  }, [canManageCredentials, prefix])

  const closeCred = useCallback(() => {
    setCred(null)
    setCredForm({ appId: '', appSecret: '', author: '' })
    setCredBusy(false)
    load()
  }, [load])

  const submitCred = useCallback(async () => {
    if (!cred || !canManageCredentials) return
    const appId = credForm.appId.trim()
    const appSecret = credForm.appSecret.trim()
    if (!appId || !appSecret) { setCredErr('AppID 和 AppSecret 都要填'); return }
    setCredBusy(true); setCredErr(''); setCredMsg('')
    try {
      const r = await saveCredentials(cred.platform, { appId, appSecret, name: cred.name, author: credForm.author.trim() }, prefix)
      if (r.ok) {
        runWhoami(cred.platform)
        closeCred()
      } else {
        setCredErr(scoped ? '凭证已保存，验证未通过。请检查开发者凭证和 IP 白名单。'
          : r.message || '验证未通过')
      }
    } catch (e) {
      setCredErr(scoped ? '操作未完成，请刷新经营账号确认授权后重试。'
        : e instanceof Error ? e.message : '保存失败')
    } finally {
      setCredBusy(false)
    }
  }, [canManageCredentials, cred, credForm, runWhoami, closeCred, prefix, scoped])

  const handleLogin = useCallback(async (a: AccountItem) => {
    if (!canLogin || !a.supported) return
    if (a.backend === 'wechat-oa') { openCred(a); return }   // 公众号走凭证表单，不扫码
    const sequence = ++qrRequest.current
    stopPoll()
    setErr('')
    whoamiRequests.current[a.platform] = (whoamiRequests.current[a.platform] || 0) + 1
    if (!scoped) setWhoamiCache(a.platform, null)
    else setWhoami({})
    setTerminalMsg('')
    setBusy(a.platform)
    setSmsCode(''); setSmsErr(''); setSmsBusy(false)
    setQrNonce(n => n + 1)
    setQr({ platform: a.platform, name: a.name, state: 'starting',
      message: '正在启动浏览器并准备二维码…', qr: '' })
    try {
      const res = await startLogin(a.platform, prefix)
      if (!aliveRef.current || qrRequest.current !== sequence) return
      if (res.mode === 'terminal') {
        setQr(null)
        setTerminalMsg(scoped ? '请在终端登录' : res.message || '请在终端登录')
        return
      }
      if (res.mode === 'credentials') {
        setQr(null)
        if (canManageCredentials) openCred(a)
        else setErr('当前绑定授权缺少管理开发者凭证权限。')
        return
      }
      let challenge = res.challengeId
      setQr({ platform: a.platform, name: a.name, state: res.state || 'starting',
        attemptId: res.attemptId, challengeId: challenge, bindingGeneration: res.bindingGeneration,
        message: scoped ? '' : res.message || '', qr: res.qr || '', qrTs: res.qrTs })
      stopPoll()
      let polling = false
      let finished = false
      let failures = 0
      const startedAt = Date.now()
      pollRef.current = setInterval(async () => {
        if (!aliveRef.current || qrRequest.current !== sequence || polling || finished) return
        if (Date.now() - startedAt > 360000) {
          finished = true
          stopPoll()
          setQr(previous => previous && ({ ...previous, state: 'expired',
            message: '登录等待超时，请关闭后重新登录', qr: '' }))
          return
        }
        polling = true
        try {
          const s = await loginStatus(a.platform, prefix)
          if (!aliveRef.current || qrRequest.current !== sequence) return
          failures = 0
          if (s.attemptId !== res.attemptId || s.bindingGeneration !== res.bindingGeneration) {
            finished = true
            stopPoll()
            setSmsCode(''); setSmsErr('')
            setQr(prev => prev && ({ ...prev, state: 'error', qr: '', message: '登录窗口已更新，请关闭本窗口后重新登录。' }))
            return
          }
          if (s.challengeId !== challenge) {
            challenge = s.challengeId
            setSmsCode(''); setSmsErr('')
          }
          if (scoped && (s.state === 'success' || s.state === 'unverified')) {
            finished = true
            stopPoll()
            setQr(prev => prev && ({ ...prev, state: 'verifying', message: '正在核对平台本人身份…', qr: '' }))
            runWhoami(a.platform, sequence)
            return
          }
          setQr(prev => prev && ({ ...prev, state: s.state, challengeId: s.challengeId,
            message: scoped ? '' : s.message, qr: s.qr, qrTs: s.qrTs }))
          if (['success', 'expired', 'error'].includes(s.state)) {
            finished = true
            stopPoll()
            if (s.state === 'success') {
              setAccounts(list => list.map(account =>
                account.platform === a.platform ? { ...account, loggedIn: true } : account))
              if (!scoped) setWhoamiCache(a.platform, null)
              runWhoami(a.platform)
            }
          }
        } catch (error: unknown) {
          if (!aliveRef.current || qrRequest.current !== sequence) return
          if (!scoped && error instanceof ApiError && error.status === 503) {
            finished = true
            stopPoll()
            setQr(previous => previous && ({ ...previous, state: 'error', message: error.message, qr: '' }))
            return
          }
          failures += 1
          if (failures >= 5) {
            finished = true
            stopPoll()
            setQr(previous => previous && ({ ...previous, state: 'error',
              message: '登录状态连接中断，请检查网络后重新登录', qr: '' }))
          }
        } finally {
          polling = false
        }
      }, 1000)
    } catch (e) {
      if (!aliveRef.current || qrRequest.current !== sequence) return
      const message = e instanceof ApiError && e.status === 429 ? e.message
        : scoped ? '无法启动登录，请刷新经营账号确认授权。'
          : e instanceof Error ? e.message : '启动登录失败'
      setQr(previous => previous && ({ ...previous, state: 'error', message, qr: '' }))
    } finally {
      if (aliveRef.current && qrRequest.current === sequence) setBusy('')
    }
  }, [canLogin, canManageCredentials, stopPoll, runWhoami, openCred, prefix, scoped])

  // 公众号后台扫码登录（数据中心取数用，独立于 AppID 凭证）
  const handleMpLogin = useCallback(async (a: AccountItem) => {
    if (!canLogin) return
    const sequence = ++qrRequest.current
    stopPoll()
    setErr('')
    if (scoped) {
      whoamiRequests.current[a.platform] = (whoamiRequests.current[a.platform] || 0) + 1
      setWhoami({})
    }
    setBusy(a.platform + ':mp')
    setSmsCode(''); setSmsErr('')
    setQrNonce(n => n + 1)
    setQr({ platform: a.platform, name: a.name + ' · 公众号后台', state: 'starting',
      message: '正在核对原会话，必要时再显示二维码…', qr: '' })
    try {
      const res = await startMpLogin(a.platform, prefix)
      if (!aliveRef.current || qrRequest.current !== sequence) return
      setQr({ platform: a.platform, name: a.name + ' · 公众号后台', state: res.state || 'starting',
        message: scoped ? '' : res.message || '', qr: res.qr || '', qrTs: res.qrTs })
      stopPoll()
      let polling = false
      let finished = false
      let failures = 0
      const startedAt = Date.now()
      pollRef.current = setInterval(async () => {
        if (!aliveRef.current || qrRequest.current !== sequence || polling || finished) return
        if (Date.now() - startedAt > 360000) {
          finished = true
          stopPoll()
          setQr(previous => previous && ({ ...previous, state: 'expired',
            message: '登录等待超时，请关闭后重新登录', qr: '' }))
          return
        }
        polling = true
        try {
          const s = await mpLoginStatus(a.platform, prefix)
          if (!aliveRef.current || qrRequest.current !== sequence) return
          failures = 0
          if (scoped && (s.state === 'success' || s.state === 'unverified')) {
            finished = true
            stopPoll()
            setQr(prev => prev && ({ ...prev, state: 'verifying', message: '正在核对公众号原始标识…', qr: '' }))
            runWhoami(a.platform, sequence)
            return
          }
          const browserFailed = 'reason' in s && s.reason === 'browser_unavailable'
          const unidentified = a.platform === 'wechat-oa' && s.state === 'success' &&
            !('accountFingerprint' in s && typeof s.accountFingerprint === 'string' && s.accountFingerprint)
          const message = browserFailed ? '本机浏览器不可用，请关闭后检查环境。原会话待核实。'
            : unidentified ? '已连接公众号后台，但身份尚未核实，请核对账号后再继续。'
            : scoped ? '' : s.message
          setQr(prev => prev && ({ ...prev, state: unidentified ? 'unverified' : s.state, message, qr: s.qr, qrTs: s.qrTs }))
          if (['success', 'expired', 'error'].includes(s.state)) {
            finished = true
            stopPoll()
            if (s.state === 'success' && !unidentified) {
              setAccounts(list => list.map(x => x.platform === a.platform ? { ...x, loggedIn: true } : x))
              setWhoami((w) => { const n = { ...w }; delete n[a.platform]; return n })
              if (!scoped) setWhoamiCache(a.platform, null)
              runWhoami(a.platform)
              load()
              completeWechatLoginReturn(a.platform)
            }
          }
        } catch (error: unknown) {
          if (!aliveRef.current || qrRequest.current !== sequence) return
          if (!scoped && error instanceof ApiError && error.status === 503) {
            finished = true
            stopPoll()
            setQr(previous => previous && ({ ...previous, state: 'error', message: error.message, qr: '' }))
            return
          }
          failures += 1
          if (failures >= 5) {
            finished = true
            stopPoll()
            setQr(previous => previous && ({ ...previous, state: 'error',
              message: '登录状态连接中断，请检查网络后重新登录', qr: '' }))
          }
        } finally {
          polling = false
        }
      }, 1000)
    } catch (e) {
      if (!aliveRef.current || qrRequest.current !== sequence) return
      const message = e instanceof ApiError && e.status === 429 ? e.message
        : scoped ? '无法启动后台登录，请刷新经营账号确认授权。'
          : e instanceof Error ? e.message : '启动后台登录失败'
      setQr(previous => previous && ({ ...previous, state: 'error', message, qr: '' }))
    } finally {
      if (aliveRef.current && qrRequest.current === sequence) setBusy('')
    }
  }, [canLogin, stopPoll, runWhoami, load, prefix, scoped])

  const handleLogout = useCallback(async (a: AccountItem) => {
    if (!canLogout) return
    if (!window.confirm(`确定退出「${a.name}」的登录？登录态将被清除，下次发布需重新扫码。`)) return
    setLogoutBusy(a.platform)
    setErr('')
    try {
      await logoutAccount(a.platform, prefix)
      if (!aliveRef.current) return
      whoamiRequests.current[a.platform] = (whoamiRequests.current[a.platform] || 0) + 1
      // 内存态立即翻未登录（同登录路径），不等 load() 回来
      setAccounts(list => list.map(x => x.platform === a.platform ? { ...x, loggedIn: false } : x))
      setWhoami((w) => { const n = { ...w }; delete n[a.platform]; return n })
      setWhoamiErrors(errors => ({ ...errors, [a.platform]: false }))
      if (!scoped) setWhoamiCache(a.platform, null)
      load()
    } catch (e) {
      if (!aliveRef.current) return
      if (scoped && e instanceof ApiError && e.status >= 500) {
        setErr('本地登录状态未能清理，请重试退出登录。')
      } else {
        setErr(scoped ? '退出结果未确认，请刷新经营账号后重试。'
          : e instanceof Error ? e.message : '退出登录失败')
      }
    } finally {
      if (aliveRef.current) setLogoutBusy('')
    }
  }, [canLogout, load, prefix, scoped])

  // 卡片真实登录态：whoami 权威（已返回则以它为准，自愈假阳性），否则用后端 last-known。
  const effLoggedIn = (a: AccountItem): boolean => {
    const w = whoami[a.platform]
    if (w && w !== 'loading') return w.loggedIn
    return !scoped && a.loggedIn
  }

  const mpUnavailable = mp?.browser === 'missing' || mp?.browser === 'unavailable'
  const mpChallenge = mp?.state === 'qr_ready' || mp?.state === 'window_login'
  const mpIdentity = whoami['wechat-oa']
  const mpVerified = !mpUnavailable && !mp?.launchFailed && mp?.state === 'success' && mp.identityRecorded &&
    mpIdentity && mpIdentity !== 'loading' && mpIdentity.loggedIn && !whoamiErrors['wechat-oa']
  const mpLabel = mpChecking ? '检查环境中…' : mpChallenge ? '需管理员扫码' : mp?.browser === 'missing' ? '浏览器未安装'
    : mpUnavailable || mp?.launchFailed ? '浏览器不可用'
    : mp?.state === 'expired' ? '扫码已超时'
    : mpVerified ? '后台已核实' : '会话待核实'

  const badge = (a: AccountItem) => {
    if (!a.supported) return <span className="badge">暂不支持</span>
    if (whoami[a.platform] === 'loading') return <span className="badge">校验中…</span>
    if (whoamiErrors[a.platform]) return <span className="badge">状态未确认</span>
    if (scoped && !whoami[a.platform]) return <span className="badge">本人待核验</span>
    if (scoped && effLoggedIn(a)) return <span className="badge badge-ok">本人已核验</span>
    if (effLoggedIn(a)) return whoami[a.platform]
      ? <span className="badge badge-ok">已登录</span> : <span className="badge">有记录 · 待核实</span>
    return <span className="badge">{whoami[a.platform] ? '未登录' : '未连接'}</span>
  }

  const visible = accounts.filter(a => {
    const identity = whoami[a.platform]
    if (![a.name, a.platform, identity && identity !== 'loading' ? identity.name || '' : ''].some(s => s.toLowerCase().includes(query.trim().toLowerCase()))) return false
    if (filter === 'all') return true
    if (a.backend === 'wechat-oa') {
      if (filter === 'unknown') return !mpVerified && !mpChallenge
      return filter === 'connected' ? !!mpVerified : mpChallenge
    }
    const uncertain = whoamiErrors[a.platform] || (!identity && a.loggedIn) || identity === 'loading'
    if (filter === 'unknown') return uncertain
    if (uncertain || !a.supported) return false
    return filter === 'connected' ? effLoggedIn(a) : !effLoggedIn(a)
  })

  const ordered = [...visible].sort((a, b) => Number(effLoggedIn(b)) - Number(effLoggedIn(a)))
  const missingTarget = Boolean(initialPlatform && focused === initialPlatform && !accounts.some(a => a.platform === initialPlatform))
  const selected = ordered.find(a => a.platform === focused) ?? (missingTarget ? undefined : ordered[0])
  const shown = scoped ? accounts : selected ? [selected] : []
  const refresh = <button className="sm-btn sm-btn--ghost" aria-label="刷新平台会话" disabled={reading} onClick={load}>
    <IconRefresh size={15} />刷新会话
  </button>
  const detail = <>
    {scoped && <div className="ac-line"><h3>平台会话</h3>{refresh}</div>}
    {err && <div role="alert">{err}</div>}
    {terminalMsg && <p role="status" className="ac-notice">{terminalMsg}</p>}
    {reading && !accounts.length && <p role="status">正在读取平台账号…</p>}
    {!reading && !err && !accounts.length && <p>暂无平台账号记录。</p>}
    {shown.map((a) => {
          const w = whoami[a.platform]
          const info = w && w !== 'loading' ? w : null
          const logged = effLoggedIn(a)
          const heading = <div className="account-card-head">
            {!scoped && <PlatformMark platform={a.platform} />}
            <span className="account-card-name">{a.name}</span>
            {a.backend === 'wechat-oa' ? <span className={mpVerified ? 'badge badge-ok' : 'badge'} role="status">{mpLabel}</span> : badge(a)}
          </div>
          const auditTime = <p>最近核验 · <VerificationTime ts={info?.ts} /></p>
          const logout = (logged || (scoped && whoamiErrors[a.platform])) && canLogout && <details className="ac-danger">
            <summary>退出登录</summary>
            <p>这会清除本机的登录状态。下次使用时需要重新登录。</p>
            <button className="sm-btn" disabled={logoutBusy === a.platform} onClick={() => handleLogout(a)}>
              {logoutBusy === a.platform ? '退出中…' : '退出登录'}
            </button>
          </details>
          if (!a.supported && a.platform === 'douyin') return <div key={a.platform} className="account-card">
            {heading}
            <p>{a.note || '当前未安装抖音适配器，可在本地准备稿件。'}</p>
            <a className="sm-btn" href="#/publish/manual">打开人工审核发布</a>
          </div>
          if (a.backend === 'wechat-oa') {
            const name = operatingName || a.name
            return <div key={a.platform} className="account-card" ref={mpPanel} tabIndex={-1}>
              {heading}
              {auditTime}
              {scoped && <p>经营账号「{name}」的绑定仍在。</p>}
              {mpChallenge ? <p>后台要求重新验证，请让「{name}」的公众号管理员用微信扫描登录二维码。</p>
                : mpUnavailable || mp?.launchFailed ? <>
                <p>请在运行本服务的电脑上恢复 Playwright 的 Chromium。浏览器启动失败时无法判断原会话是否有效。</p>
                <details>
                  <summary>如何恢复原会话</summary>
                  <p>{mp?.configuredDirectory
                    ? '先检查已配置的 PLAYWRIGHT_BROWSERS_PATH 目录是否可用。'
                    : '使用原系统用户和项目 Python 环境检查浏览器缓存。'}
                    缺少浏览器时，可在该环境执行 <code>python -m playwright install chromium</code>。</p>
                  <p>保留原账号、绑定和浏览器资料目录。恢复后先检查环境，再点击登录，系统会优先尝试原会话。</p>
                </details>
              </>
                : mpVerified ? <p>公众号后台会话已核实。{info?.name}</p>
                : <p>{mp ? '点击登录后会先核对原会话。' : '暂时无法检查本机环境，请重试。'}
                  如后台要求扫码，请由「{name}」的公众号管理员用微信确认。</p>}
              <div className="sm-actions account-login-actions">
                <button type="button" className="sm-btn" onClick={inspectMp} disabled={mpChecking}>检查本机环境</button>
                {scoped && canIdentify && <button type="button" className="sm-btn" disabled={w === 'loading'}
                  onClick={() => runWhoami(a.platform)}>{w === 'loading' ? '校验中…' : '校验账号'}</button>}
                {canLogin && <button type="button" className="sm-btn sm-btn--primary"
                  disabled={mpChecking || !mp || (mpUnavailable && !mpChallenge) || busy === a.platform + ':mp' || w === 'loading'}
                  onClick={() => void handleMpLogin({ ...a, name })}>
                  {mpChallenge ? '继续扫码登录' : '登录并核对原会话'}
                </button>}
              </div>
              {!canLogin && <p>当前绑定没有登录权限，请先核对授权。</p>}
              {canManageCredentials && <button className="sm-btn" onClick={() => openCred(a)}>配置开发者凭证</button>}
              {logout}
            </div>
          }
          return (
            <div key={a.platform} className="account-card">
              {heading}
              {auditTime}

              {!scoped && whoamiErrors[a.platform] && (
                <div className="account-card-note" role="status">未能确认当前账号状态，已保留原有记录。请重试校验。</div>
              )}
              {logged && info && (
                <div className="account-identity">
                  <Avatar url={info.avatar} name={info.name || a.name} />
                  <span className="account-nick">{info.name || '（已登录）'}</span>
                </div>
              )}
              {!logged && a.note && <div className="account-card-note">{a.note}</div>}

              <div className="sm-actions account-login-actions">
                {logged ? (
                  <>
                    <button className="sm-btn sm-btn--primary"
                      disabled={busy === a.platform || busy === a.platform + ':mp' || w === 'loading'}
                      onClick={() => runWhoami(a.platform)}>
                      {w === 'loading' ? '校验中…' : whoamiErrors[a.platform] ? '重试校验' : '校验账号'}
                    </button>

                  </>
                ) : (
                  <>
                    {canLogin && <button className="sm-btn sm-btn--primary"
                      disabled={!a.supported || busy === a.platform || busy === a.platform + ':mp' || w === 'loading'}
                      onClick={() => handleLogin(a)}>
                      {(busy === a.platform || busy === a.platform + ':mp') ? '启动中…' : '登录'}
                    </button>}
                    {a.supported && (scoped || a.backend !== 'biliup') && (
                      <button className="sm-btn"
                        disabled={busy === a.platform || busy === a.platform + ':mp' || w === 'loading'}
                        onClick={() => runWhoami(a.platform)}>
                        {w === 'loading' ? '校验中…' : whoamiErrors[a.platform] ? '重试校验' : '校验账号'}
                      </button>
                    )}
                  </>
                )}
              </div>
              {!canLogin && !logged && <p>当前授权不包含登录权限。</p>}
              {logout}
            </div>
          )
        })}
  </>
  return (
    <section className="platform-logins" aria-label="平台登录状态">
      {!scoped && <div className="ac-line"><p>本机保存的平台登录记录，独立于经营账号的绑定和权限。</p>{refresh}</div>}
      {!reading && missingTarget && <p role="status">本机没有该平台的登录入口，请选择其他平台。</p>}
      {scoped || !accounts.length ? detail : <AccountDirectory label="平台会话" searchLabel="搜索登录平台" placeholder="搜索昵称或平台"
        query={query} onQuery={setQuery} filter={filter} onFilter={setFilter} filterLabel="筛选登录状态"
        options={{ all: '全部状态', connected: '已登录', offline: '未连接', unknown: '待核实' }}
        rows={ordered.map(a => {
          const w = whoami[a.platform]
          const nickname = w && w !== 'loading' && w.loggedIn ? w.name : ''
          return { id: a.platform, title: nickname || a.name, platform: a.platform,
            subtitle: nickname ? a.name : a.backend === 'wechat-oa' ? '公众号后台' : a.loggedIn ? '本机有登录记录' : '',
            status: a.backend === 'wechat-oa' ? <span className={mpVerified ? 'badge badge-ok' : 'badge'}>{mpLabel}</span> : badge(a) }
        })}
        current={selected?.platform} onChoose={id => { setFocused(id); setDetailOpen(true) }}
        detailOpen={detailOpen && !!selected} onBack={() => setDetailOpen(false)}>
        {detail}
      </AccountDirectory>}

      {qr && (
        <AccountDialog label={'登录 ' + qr.name} dismiss={closeQr}>
          <div className="modal" style={{ width: 360, maxWidth: '100%', textAlign: 'center' }}
            onClick={e => e.stopPropagation()}>
            <h3 style={{ margin: '0 0 4px' }}>登录 {qr.name}</h3>
            <div style={{ fontSize: 13, marginBottom: 14,
              color: qr.state === 'success' ? 'var(--green)'
                : ['error', 'expired'].includes(qr.state) ? 'var(--red)' : 'var(--text-secondary)' }}>
              {/* 窗口登录（X）没有二维码，expired 表示「窗口登录超时」而非「二维码过期」 */}
              {(qr.state === 'expired' && !qr.qr ? '登录超时/未完成' : STATE_LABEL[qr.state]) || qr.state}
              {qr.message ? ` — ${qr.message}` : ''}
            </div>
            {qr.state === 'sms_required' ? (
              <div style={{ padding: '6px 4px 2px' }}>
                <div style={{ fontSize: 13, marginBottom: 10,
                  color: /错误|过期|失败|重新|未找到|未完成|不正确|失效/.test(qr.message || '')
                    ? 'var(--red)' : 'var(--text-secondary)' }}>
                  {qr.message || '平台风控要求短信验证，验证码已发到你手机，请输入：'}
                </div>
                <input
                  key={qr.challengeId} disabled={smsBusy}
                  value={smsCode}
                  onChange={e => setSmsCode(e.target.value.replace(/\D/g, '').slice(0, 8))}
                  onKeyDown={(e) => { if (e.key === 'Enter') void submitSms() }}
                  aria-label="短信验证码" placeholder="短信验证码" inputMode="numeric" autoFocus
                  style={{ width: '100%', boxSizing: 'border-box', textAlign: 'center',
                    letterSpacing: 6, fontSize: 20, padding: '10px 12px',
                    border: '1px solid var(--border)', borderRadius: 8 }} />
                {smsErr && <div style={{ color: 'var(--red)', fontSize: 12, marginTop: 6 }}>{smsErr}</div>}
                <button className="sm-btn sm-btn--primary btn-block" style={{ marginTop: 12 }}
                  disabled={smsBusy || !qr.attemptId || !qr.challengeId} onClick={submitSms}>
                  {smsBusy ? '提交中…' : '提交验证码'}
                </button>
              </div>
            ) : qr.state === 'qr_ready' && qr.qr ? (
              <>
                {qr.platform === 'wechat-oa' && <p>原会话未能直接登录，请由「{operatingName || '微信公众号'}」的管理员使用微信扫码确认。</p>}
                <img className="qr-img" src={scoped ? authQrUrl(prefix, qr.platform, qr.qr.includes('wechat-oa-mp'), qr.qrTs || qrNonce) : `/api/accounts/wechat-oa/mp-login/qr?v=${qr.qrTs || qrNonce}`} alt="登录二维码" />
              </>
            ) : qr.state === 'scanned' ? (
              <div className="loading" style={{ padding: 40 }}><div className="spinner" />
                {qr.message || '扫码成功，请在手机上确认登录，正在等待平台验证…'}
              </div>
            ) : qr.state === 'verifying' ? (
              <div className="loading" style={{ padding: 40 }}><div className="spinner" />{qr.message || '正在验证验证码，登录中…'}</div>
            ) : qr.state === 'window_login' ? (
              // 无扫码平台（X）：本机弹有头浏览器窗口，用户在窗口里手动登录
              <div className="loading" style={{ padding: 40 }}><div className="spinner" />
                {qr.message || '请在弹出的浏览器窗口中完成登录'}</div>
            ) : qr.state === 'unverified' ? (
              <p>{qr.message || '暂时不能确认该账号可提交稿件。'}</p>
            ) : qr.state === 'success' ? (
              <div style={{ fontSize: 48, padding: 40 }}>✅</div>
            ) : ['error', 'expired'].includes(qr.state) ? (
              <div style={{ fontSize: 13, color: 'var(--red)', padding: 30 }}>
                {qr.message || '登录失败'}<br />
                {qr.platform === 'wechat-oa' ? '请保留当前绑定，先在账号页检查本机环境。'
                  : scoped ? '请刷新经营账号确认授权后重试。' : '请根据上方具体原因排查；可关闭后重试，日志在 outputs/_login/。'}
              </div>
            ) : (
              <div className="loading" style={{ padding: 40 }}><div className="spinner" />准备二维码…</div>
            )}
            <div style={{ marginTop: 16 }}>
              <button className="sm-btn" onClick={closeQr}>{qr.state === 'success' ? '完成' : '关闭'}</button>
            </div>
          </div>
        </AccountDialog>
      )}

      {cred && (
        <AccountDialog label={'配置 ' + cred.name} dismiss={closeCred}>
          <div className="modal" style={{ width: 420, maxWidth: '100%' }} onClick={e => e.stopPropagation()}>
            <h3 style={{ margin: '0 0 4px' }}>配置 {cred.name}</h3>
            <div style={{ fontSize: 13, color: 'var(--text-secondary)', marginBottom: 14, lineHeight: 1.6 }}>
              公众号用官方接口发布，需填开发者凭证（公众平台 → 设置与开发 → 开发接口管理）。<br />
              请将本服务器出口 IP 加入公众号「IP 白名单」，否则报 40164。文章发到<b>草稿箱</b>，群发请到 mp 后台确认。
            </div>
            {credMsg && <div style={{ fontSize: 13, color: 'var(--green)', marginBottom: 10 }}>{credMsg}</div>}
            <label htmlFor="login-appId" style={{ fontSize: 13, color: 'var(--text-secondary)' }}>AppID</label>
            <input className="sm-field" id="login-appId" value={credForm.appId} autoFocus
              onChange={e => setCredForm(f => ({ ...f, appId: e.target.value.trim() }))}
              placeholder="wx..." />
            <label htmlFor="login-appSecret" style={{ fontSize: 13, color: 'var(--text-secondary)' }}>AppSecret</label>
            <input className="sm-field" id="login-appSecret" value={credForm.appSecret} type="password" autoComplete="new-password"
              onChange={e => setCredForm(f => ({ ...f, appSecret: e.target.value.trim() }))}
              placeholder="开发者密钥（不会回显）" />
            <label htmlFor="login-author" style={{ fontSize: 13, color: 'var(--text-secondary)' }}>默认作者（可选）</label>
            <input className="sm-field" id="login-author" value={credForm.author}
              onChange={e => setCredForm(f => ({ ...f, author: e.target.value }))}
              placeholder="文章署名" />
            {credErr && <div style={{ color: 'var(--red)', fontSize: 13, marginTop: 8 }}>{credErr}</div>}
            <div className="sm-actions">
              <button className="sm-btn sm-btn--primary" disabled={credBusy} onClick={submitCred}>
                {credBusy ? '验证中…' : '保存并验证'}
              </button>
              <button className="sm-btn" onClick={closeCred}>关闭</button>
            </div>
          </div>
        </AccountDialog>
      )}
    </section>
  )
}

function AccountDialog({ label, dismiss, children }: { label: string; dismiss: () => void; children: React.ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    const trigger = document.activeElement
    dialog.showModal()
    return () => {
      dialog.close()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true })
    }
  }, [])
  return <dialog className="account-dialog" onKeyDown={cycleDialogFocus} ref={ref} aria-label={label}
    onCancel={e => { e.preventDefault(); dismiss() }}
    onClick={e => { if (e.target === e.currentTarget) dismiss() }}>
    {children}
  </dialog>
}
