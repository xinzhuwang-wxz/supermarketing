// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { Dispatch, ReactNode, SetStateAction } from 'react'
import { RadarSettings } from './LeadRadar'
import EnvBoard from './EnvBoard'
import { installBatch, resumeInstall, savedInstall, type InstallTicket } from '../lib/envInstall'
import HarnessSettings from './HarnessSettings'
import WorkRunHealth from './WorkRunHealth'
import DshToolBudgetSettings from './DshToolBudgetSettings'
import SearchToolSettings from './SearchToolSettings'
import SettingsSelect, { OptionsDropdown } from './SettingsSelect'
import type { JobView } from './EnvBoard'
import {
  fetchEnvTools, serviceMessage,
  fetchModelChannels, runChannelSelftest, saveModelConfig,
  fetchLocalAgents, enableLocalAgent, fetchAvailableModels,
  fetchProxySettings, saveProxySettings, checkLoopbackProxy, restartGateway, fetchDshToolBudget,
} from '../lib/api'
import type { EnvTool, ModelRow, SelftestResult, LocalAgentInfo, ProxySettings, LoopbackProxyEndpoint } from '../lib/api'
import { IconDatabase, IconSlidersHorizontal, IconPackage, IconGlobe, IconAudioWaveform, IconMonitor, IconGear } from './settingsIcons'
import { IconChat, IconChevron, IconFile, IconImage, IconMic, IconMusic, IconPlus, IconSearch, IconVideo } from './icons'
import { cycleDialogFocus } from '../lib/navigationFocus'
import './SettingsPanel.css'

const AboutSettings = lazy(() => import('./AboutSettings'))

interface Props {
  onClose: () => void
  versionCheck?: ReactNode
  /** 只在对话服务未配置时显示首次引导。 */
  banner?: string
  initialTarget?: SettingsTarget
  installWarnings?: unknown
}

type Sec = 'radar' | 'model' | 'search' | 'env' | 'more' | 'runtime' | 'budget' | 'health' | 'about'
type Chan = 'chat' | 'transcribe' | 'speech' | 'image' | 'video' | 'music'
type Page = Chan | Exclude<Sec, 'model'>
export type SettingsTarget = Chan | 'radar' | 'runtime' | 'env' | 'menu'

const CHANNELS = [
  { id: 'chat', label: '对话与写作', icon: IconChat },
  { id: 'transcribe', label: '语音转写', icon: IconAudioWaveform },
  { id: 'speech', label: '配音', icon: IconMic },
  { id: 'image', label: '生图', icon: IconImage },
  { id: 'video', label: '视频', icon: IconVideo },
  { id: 'music', label: '音乐', icon: IconMusic },
] as const

const GROUPS = [
  { title: '服务连接', pages: CHANNELS },
  { title: '工具', pages: [
    { id: 'search', label: '检索与网页读取', icon: IconGlobe },
    { id: 'radar', label: '潜在客户雷达', icon: IconSearch },
  ] },
  { title: '高级设置', pages: [
    { id: 'runtime', label: '运行环境', icon: IconMonitor },
    { id: 'health', label: '后台运行', icon: IconDatabase },
    { id: 'budget', label: '工具预算', icon: IconSlidersHorizontal },
    { id: 'env', label: '环境安装', icon: IconPackage },
    { id: 'more', label: '网络与网关', icon: IconGear },
    { id: 'about', label: '关于 SuperMarketing', icon: IconFile },
  ] },
] as const

const isChannel = (page: Page): page is Chan => CHANNELS.some(c => c.id === page)
const OLLAMA_ADDRESS = 'http://127.0.0.1:11434/v1'

/** 后台繁忙（整机高负载）时的抗抖动取数：单次超时即重试，撑过多秒级接口延迟。 */
async function fetchWithRetry<T>(fn: () => Promise<T>, tries = 4, timeoutMs = 18000): Promise<T> {
  let lastErr: unknown = new Error('取数失败')
  for (let i = 0; i < tries; i += 1) {
    try {
      return await new Promise<T>((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('请求超时')), timeoutMs)
        fn().then(
          (v) => { clearTimeout(timer); resolve(v) },
          (e) => { clearTimeout(timer); reject(e) },
        )
      })
    } catch (e) {
      lastErr = e
    }
  }
  throw lastErr
}

/** 后端放在 model/baseUrl 里的展示占位串——提交前要清掉，它们不是真实配置值。 */
const PLACEHOLDERS = new Set(['—', '官方', '（未配置）', '本机', '内建默认'])

const hhmm = (ts: number) => {
  const d = new Date(ts * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

const cacheKeyFor = (r: ModelRow, board: string) => {
  const base = (r.baseUrl || '').trim().replace(/\/+$/, '')
  if (!base) return ''
  return `${board}::${r.slot}::${r.name}::${base}::${r.slot === 'custom' ? (r.protocol || 'openai') : (r.type === 'anthropic' ? 'anthropic' : 'openai')}`
}

export default function SettingsPanel({ onClose, banner = '', installWarnings, initialTarget = 'chat', versionCheck }: Props) {
  const warnings = Array.isArray(installWarnings) ? installWarnings.flatMap((warning: unknown) => {
    if (!warning || typeof warning !== 'object' || !('label' in warning) ||
        typeof warning.label !== 'string' || !warning.label.trim()) return []
    return [{
      label: warning.label,
      detail: 'detail' in warning && typeof warning.detail === 'string' ? warning.detail : '',
      fix: 'fix' in warning && typeof warning.fix === 'string' ? warning.fix : '',
    }]
  }) : []
  const [page, setPage] = useState<Page>(initialTarget === 'menu' ? 'chat' : initialTarget)
  const [directorySearch,setDirectorySearch] = useState('')
  const [filterModel,setFilterModel] = useState('')
  const [focusModel,setFocusModel] = useState('')
  const [directory, setDirectory] = useState(initialTarget === 'menu')
  const [visited, setVisited] = useState(() => new Set<Page>([page]))
  const sec: Sec = isChannel(page) ? 'model' : page
  const chan = isChannel(page) ? page : 'chat'
  const modal = useRef<HTMLDialogElement>(null)
  const title = useRef<HTMLHeadingElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const [runtimeDirty, setRuntimeDirty] = useState(false)
  const [runtimeError, setRuntimeError] = useState('')
  const [budgetDirty, setBudgetDirty] = useState(false)
  const [searchDirty, setSearchDirty] = useState(false)
  const [radarDirty, setRadarDirty] = useState(false)
  const [runtimeBusy, setRuntimeBusy] = useState(false)
  const [budgetBusy, setBudgetBusy] = useState(false)
  const [radarBusy, setRadarBusy] = useState(false)
  const [searchBusy, setSearchBusy] = useState(false)
  const [harness, setHarness] = useState('')
  const [selectedHarness, setSelectedHarness] = useState('')

  // ── 环境安装（引擎真实数据） ──────────────────────────────
  const [tools, setTools] = useState<EnvTool[]>([])
  const [python, setPython] = useState('')
  const [envLoading, setEnvLoading] = useState(true)
  const [envError, setEnvError] = useState('')
  const [jobs, setJobs] = useState<Record<string, JobView>>({})
  const runningRef = useRef(false)

  const environmentRequest = useRef(0)
  const refreshEnv = useCallback((force = false) => {
    const id = ++environmentRequest.current
    return fetchWithRetry(() => fetchEnvTools(force))
      .then((d) => {
        if (id !== environmentRequest.current) return
        setEnvError('')
        setTools(d.tools || [])
        setPython(d.python || '')
      })
      .catch((e) => {
        if (id === environmentRequest.current) setEnvError(e instanceof Error ? `环境体检失败：${e.message}` : '环境体检失败')
      })
      .finally(() => { if (id === environmentRequest.current) setEnvLoading(false) })
  }, [])

  useEffect(() => {
    if (sec === 'env' || (sec === 'model' && chan === 'transcribe')) void refreshEnv()
  }, [sec, chan, refreshEnv])

  // ── 更多设置：网络代理（EASEL_PROXY，落 .env，保存即生效） ──────────────
  const [proxyCfg, setProxyCfg] = useState<ProxySettings | null>(null)
  const [proxyLoading, setProxyLoading] = useState(true)
  const [proxyReload, setProxyReload] = useState(0)
  const [proxyInput, setProxyInput] = useState('')
  const [proxyBusy, setProxyBusy] = useState(false)
  const [proxyMsg, setProxyMsg] = useState('')
  const [restartBusy, setRestartBusy] = useState(false)
  const [restartMsg, setRestartMsg] = useState('')
  const [proxyErr, setProxyErr] = useState('')
  const [proxyCheckBusy, setProxyCheckBusy] = useState(false)
  const [proxyEndpoints, setProxyEndpoints] = useState<LoopbackProxyEndpoint[] | null>(null)

  const visitedProxy = visited.has('more')
  useEffect(() => {
    if (!visitedProxy) return
    let active = true
    fetchProxySettings()
      .then((d) => {
        if (active) { setProxyCfg(d); setProxyInput(d.proxy); setProxyMsg('') }
      })
      .catch(() => { if (active) setProxyErr('读取代理配置失败') })
      .finally(() => { if (active) setProxyLoading(false) })
    return () => { active = false }
  }, [visitedProxy, proxyReload])

  const saveProxy = async (value?: string) => {
    if (!proxyCfg || proxyLoading) return
    const proxy = (value ?? proxyInput).trim()
    setProxyBusy(true); setProxyErr(''); setProxyMsg('')
    try {
      const r = await saveProxySettings(proxy)
      setProxyEndpoints(null)
      setProxyCfg({ proxy: r.proxy, source: (r.source as ProxySettings['source']) || 'none' })
      setProxyInput(r.proxy)
      setProxyMsg(r.proxy ? '代理已保存并生效' : '已清除代理配置')
    } catch (e) {
      setProxyErr(e instanceof Error ? e.message : '保存失败')
    } finally {
      setProxyBusy(false)
    }
  }

  const clearProxy = () => { void saveProxy('') }

  const checkProxy = async () => {
    if (proxyCheckBusy || proxyBusy) return
    setProxyCheckBusy(true)
    setProxyErr('')
    setProxyEndpoints(null)
    try {
      const result = await checkLoopbackProxy()
      setProxyEndpoints(result.endpoints)
    } catch (error) {
      setProxyErr(error instanceof Error ? error.message : '无法检查本机代理')
    } finally {
      setProxyCheckBusy(false)
    }
  }

  const mounted = useRef(false)
  const restartPoll = useRef<number | undefined>(undefined)
  const restartService = useCallback(async (ready?: () => Promise<boolean>) => {
    if (restartBusy) return
    if (!window.confirm('重启本机服务会自动刷新页面，未保存的修改将丢失。确定继续？')) return
    setRestartBusy(true); setRestartMsg('已请求重启，等待服务恢复…')
    try {
      const result = await restartGateway()
      if (!mounted.current) return
      if (!result.ok) { setRestartMsg(serviceMessage(result.note, '重启请求未被接受')); setRestartBusy(false); return }
      setRestartMsg('已请求重启，等待服务恢复…')
      const deadline = Date.now() + 90_000
      let probing = false
      const timer = window.setInterval(async () => {
        if (Date.now() > deadline) {
          window.clearInterval(timer)
          restartPoll.current = undefined
          setRestartBusy(false)
          setRestartMsg('服务尚未恢复，请稍后刷新。若仍无法连接，请联系管理员。')
          return
        }
        if (probing) return
        probing = true
        try {
          const probe = await fetch('/api/status', { cache: 'no-store' })
          if (!probe.ok || restartPoll.current !== timer || (ready && !await ready())) return
          if (restartPoll.current !== timer) return
          window.clearInterval(timer)
          restartPoll.current = undefined
          window.location.reload()
        } catch { /* service is restarting */ }
        finally { probing = false }
      }, 1500)
      restartPoll.current = timer
    } catch (error) {
      setRestartMsg(error instanceof Error ? error.message : '重启请求失败')
      setRestartBusy(false)
    }
  }, [restartBusy])

  const [busyInstalling, setBusyInstalling] = useState(false)
  const [install] = useState(() => {
    try { return { ticket: savedInstall(), error: '' } }
    catch (error) { return { ticket: undefined, error: error instanceof Error ? error.message : '安装记录不可读' } }
  })
  const [installError, setInstallError] = useState(install.error)
  const [paused, setPaused] = useState<InstallTicket | undefined>(install.ticket)
  const [remaining, setRemaining] = useState<string[]>([])
  useEffect(() => {
    mounted.current = true
    const poll = restartPoll
    return () => {
      mounted.current = false
      window.clearInterval(poll.current)
      poll.current = undefined
    }
  }, [])

  async function runInstall(ids: string[], original?: InstallTicket) {
    if (runningRef.current || (paused && !original)) return
    runningRef.current = true
    setBusyInstalling(true)
    setInstallError('')
    setRemaining([])
    const observer = {
      active: () => mounted.current,
      update: (id: string, state: JobView['state'], line: string, detail?: string | null) => {
        if (mounted.current) setJobs(prev => ({ ...prev, [id]: { state, line, detail } }))
      },
    }
    try {
      const pending = original
        ? (await resumeInstall(original, observer) ? undefined : original)
        : await installBatch(ids, observer)
      if (!mounted.current) return
      setPaused(pending)
      if (pending) {
        observer.update(pending.id, 'unknown', '等待查回')
        return
      }
      if (original) setRemaining(original.remaining)
      await refreshEnv(true)
      setJobs(prev => Object.fromEntries(Object.entries(prev).filter(([, job]) => job.state === 'fail')))
    } catch (error) {
      setInstallError(error instanceof Error ? error.message : '安装已暂停，请核对原任务。')
    } finally {
      runningRef.current = false
      setBusyInstalling(false)
    }
  }

  const anyRunning = busyInstalling || !!paused
  const okCount = tools.filter(t => t.state === 'ok').length
  const total = tools.length

  // ── 模型配置（真值只读 + 真自测） ────────────────────────
  const [chatRows, setChatRows] = useState<ModelRow[]>([])
  const [chatRevision, setChatRevision] = useState<string>()
  const [chatComparison, setChatComparison] = useState<{ revision: string; rows: ModelRow[]; primary: string }>()
  const [checkingChat, setCheckingChat] = useState(false)
  const [transRows, setTransRows] = useState<ModelRow[]>([])
  const [mediaRows, setMediaRows] = useState<Record<string, ModelRow[]>>({})
  const [narratorVoiceId, setNarratorVoiceId] = useState('')
  const [savedNarratorVoice, setSavedNarratorVoice] = useState('')
  const [narratorVoiceLocked, setNarratorVoiceLocked] = useState(false)
  const [savedNote, setSavedNote] = useState('')
  const [modelReload, setModelReload] = useState(0)
  const configurationKey = JSON.stringify([harness, selectedHarness, modelReload])
  const [configurationLoad, setConfigurationLoad] = useState({ key: configurationKey, pending: true })
  if (configurationKey !== configurationLoad.key) setConfigurationLoad({ key: configurationKey, pending: true })
  const modelLoading = configurationLoad.pending
  const [savedRows, setSavedRows] = useState<Partial<Record<Chan, ModelRow[]>>>({})
  const [modelErr, setModelErr] = useState('')
  const [selftest, setSelftest] = useState<{ channel: string; byBase: Record<string, SelftestResult> } | null>(null)
  const [testing, setTesting] = useState(false)
  const [selftestNote, setSelftestNote] = useState('')
  // 本机 agent CLI（Claude Code / Gemini CLI…）：装了并登录过就免 API key
  const [localAgents, setLocalAgents] = useState<LocalAgentInfo[]>([])
  const [localAgentsErr, setLocalAgentsErr] = useState('')
  const [localAgentsCheck, setLocalAgentsCheck] = useState(0)
  const agentsKey = JSON.stringify([harness, localAgentsCheck])
  const [agentLoad, setAgentLoad] = useState({ key: agentsKey, pending: true })
  if (agentLoad.key !== agentsKey) setAgentLoad({ key: agentsKey, pending: true })
  const localAgentsLoading = agentLoad.pending
  const [enabling, setEnabling] = useState('')
  // 每个本机 agent 行上选中的模型（'' = 用该家默认）。
  const [laModels, setLaModels] = useState<Record<string, string>>({})
  const [localAgentNote, setLocalAgentNote] = useState('')

  // 拉取模型列表：{ 通道#行号 → { loading, models, err } }。结果按 baseUrl 落 localStorage（7 天过期），
  // 刷新页面/重开设置不用重新拉。
  // 键必须带通道前缀：六个通道共用 renderBoard，裸行号会让「对话」通道拉到的
  // 模型列表串到「生图」同名行上（下拉可选到另一个 provider 的模型）。
  const [modelLists, setModelLists] = useState<Record<string, {
    endpoint: string
    request: symbol
    loading: boolean
    models: string[]
    err: string
    fetchedAt?: number
  }>>({})
  const pendingCatalogRequests = useRef(new Map<string, symbol>())
  useEffect(() => {
    const pending = pendingCatalogRequests.current
    return () => pending.clear()
  }, [])
  // 缓存按通道、服务商、地址和协议区分，7 天过期。
  const [modelCache, setModelCache] = useState<Record<string, { models: string[]; fetchedAt: number }>>(() => {
    try {
      const raw = localStorage.getItem('easel_model_lists')
      return raw ? JSON.parse(raw) : {}
    } catch { return {} }
  })
  // 自定义下拉面板的展开状态与收起检测（键同样带通道前缀，见 modelLists）
  const [openDd, setOpenDd] = useState<Record<string, HTMLElement>>({})
  const [weekAgo, setWeekAgo] = useState(() => Date.now() - 7 * 24 * 3600 * 1000)

  useEffect(() => {
    if (harness !== 'openclaw' && harness !== 'dsh') return
    let alive = true
    fetchWithRetry(() => fetchLocalAgents(), 3, 20000)
      .then((d) => { if (alive) { setLocalAgentsErr(''); setLocalAgents(d.agents || []) } })
      .catch((e) => { if (alive) setLocalAgentsErr(e instanceof Error ? e.message : '探测失败') })
      .finally(() => { if (alive) setAgentLoad({ key: agentsKey, pending: false }) })
    return () => { alive = false }
  }, [harness, agentsKey])

  const doEnableAgent = useCallback(async (id: string, model = '') => {
    setEnabling(id)
    setLocalAgentNote('')
    try {
      const d = await enableLocalAgent(id, model)
      setLocalAgentNote(d.note || '已接入')
      setLocalAgents(as => as.map(a => a.id === id ? { ...a, ...d.agent, configured: true }
        : d.agent.selected ? { ...a, selected: false } : a))
      setLaModels(({ [id]: _applied, ...drafts }) => drafts)
    } catch (e) {
      setLocalAgentNote(e instanceof Error ? e.message : '接入失败')
    } finally {
      setEnabling('')
    }
  }, [])

  const pullModels = useCallback(async (key: string, r: ModelRow, channel: string) => {
    const endpoint = cacheKeyFor(r, channel)
    const request = Symbol()
    pendingCatalogRequests.current.set(endpoint, request)
    setModelLists(m => ({ ...m, [key]: { endpoint, request, loading: true,
      models: m[key]?.endpoint === endpoint ? m[key].models : [], err: '' } }))
    try {
      const proto = r.slot === 'custom' ? (r.protocol || 'openai') : (r.type === 'anthropic' ? 'anthropic' : 'openai')
      const base = PLACEHOLDERS.has(r.baseUrl) ? '' : r.baseUrl
      const d = await fetchAvailableModels(base || '', r.keyNew || '', proto, r.slot || '', r.name || '', channel)
      const fetchedAt = Date.now()
      setModelLists((m) => {
        const current = Object.keys(m).find(id => m[id].request === request)
        return current ? { ...m, [current]: { endpoint, request, loading: false, models: d.models,
          err: d.models.length ? '' : '服务商未返回可选模型', fetchedAt } } : m
      })
      if (endpoint && d.models.length && pendingCatalogRequests.current.get(endpoint) === request) {
        setModelCache((c) => {
          const next = { ...c, [endpoint]: { models: d.models, fetchedAt } }
          try { localStorage.setItem('easel_model_lists', JSON.stringify(next)) } catch { /* 忽略 */ }
          return next
        })
      }
    } catch (e) {
      setModelLists((m) => {
        const current = Object.keys(m).find(id => m[id].request === request)
        return current ? { ...m, [current]: { ...m[current], loading: false, err: e instanceof Error ? e.message : '拉取失败' } } : m
      })
    } finally {
      if (pendingCatalogRequests.current.get(endpoint) === request) pendingCatalogRequests.current.delete(endpoint)
    }
  }, [setModelLists])

  useEffect(() => {
    let alive = true
    if (!harness) return
    pendingCatalogRequests.current.clear()
    const configuration = ['api', 'openclaw', 'dsh'].includes(selectedHarness) ? selectedHarness : undefined
    fetchWithRetry(() => fetchModelChannels(configuration), 5, 15000)
      .then((d) => {
        if (!alive) return
        setSavedNote('')
        setSelftest(null)
        setSelftestNote('')
        setModelLists({})
        setOpenDd({})
        const rows = {
          chat: d.channels.chat.rows || [],
          transcribe: d.channels.transcribe.rows || [],
          image: d.channels.image?.rows || [],
          video: d.channels.video?.rows || [],
          music: d.channels.music?.rows || [],
          speech: d.channels.speech?.rows || [],
        }
        setChatRows(rows.chat)
        setChatRevision(d.chatRevision)
        setChatComparison(undefined)
        setTransRows(rows.transcribe)
        setMediaRows({ image: rows.image, video: rows.video, music: rows.music, speech: rows.speech })
        setSavedRows(rows)
        setNarratorVoiceId(d.channels.speech?.narratorVoiceId ?? '')
        setSavedNarratorVoice(d.channels.speech?.narratorVoiceId ?? '')
        setNarratorVoiceLocked(d.channels.speech?.narratorVoiceLocked ?? false)
        setModelErr('')
      })
      .catch((e) => { if (alive) setModelErr(e instanceof Error ? e.message : '模型配置读取失败') })
      .finally(() => { if (alive) setConfigurationLoad({ key: configurationKey, pending: false }) })
    return () => { alive = false }
  }, [harness, selectedHarness, configurationKey])

  const doSelftest = async (channel: string) => {
    setTesting(true)
    setSelftest({ channel, byBase: {} })
    setSavedNote('')
    setSelftestNote('')
    try {
      const r = await runChannelSelftest(channel)
      const byBase: Record<string, SelftestResult> = {}
      r.results.forEach((x) => { byBase[x.baseUrl] = x })
      setSelftest({ channel, byBase })
      const failed = r.results.filter(item => !item.ok)
      if (!r.results.length) setSelftestNote(channel === 'chat' && harness === 'dsh'
        ? '没有可检查的 API 服务商配置' : '没有可测试的已配置服务')
      else setSelftestNote(failed.length
        ? `测试失败 · ${failed.length}/${r.results.length} 个连接未通过。${serviceMessage(failed[0].detail, '请检查服务地址、模型和访问密钥')}`
        : `${hhmm(r.testedAt)} 测试通过 · ${r.results.length} 个连接`)
      void refreshEnv()
    } catch (e) {
      setSelftestNote(e instanceof Error && !e.message.includes('尚未确认')
        ? `连接测试失败，${e.message}` : '未收到测试结果，请检查服务地址和连接后再试')
    } finally {
      setTesting(false)
    }
  }

  // ── 模型配置可编辑（v2）：保存到 .env / openclaw ──────────
  const [saving, setSaving] = useState(false)
  const [savedChannel, setSavedChannel] = useState<Chan>()
  const rowsByChannel = { ...mediaRows, chat: chatRows, transcribe: transRows } as Record<Chan, ModelRow[]>
  const dirtyChannels = CHANNELS.filter(({ id }) => savedRows[id] &&
    (JSON.stringify(savedRows[id]) !== JSON.stringify(rowsByChannel[id])
      || (id === 'speech' && narratorVoiceId !== savedNarratorVoice)))
  const dirty = dirtyChannels.some(item => item.id === chan)
  const busy = saving || checkingChat || proxyBusy || !!enabling || runtimeBusy || budgetBusy || searchBusy || radarBusy
  const dirtyPages = new Set<Page>(dirtyChannels.map(c => c.id))
  if (Object.keys(laModels).length) dirtyPages.add('chat')
  if (runtimeDirty) dirtyPages.add('runtime')
  if (budgetDirty) dirtyPages.add('budget')
  if (radarDirty) dirtyPages.add('radar')
  if (searchDirty) dirtyPages.add('search')
  if (proxyCfg && proxyCfg.proxy !== proxyInput) dirtyPages.add('more')
  const dirtyNames = GROUPS.flatMap(group => group.pages.filter(item => dirtyPages.has(item.id)).map(item => item.label))


  const checkChat = async () => {
    setCheckingChat(true)
    setSavedChannel('chat')
    try {
      const result = await fetchModelChannels()
      if (result.transport !== 'dsh' || !result.chatRevision) {
        setSavedNote('当前运行环境已变化，请核对运行环境。表单仍保留在本窗口。')
        return
      }
      setChatComparison({ rows: result.channels.chat.rows, revision: result.chatRevision, primary: result.primary })
      setSavedNote(result.chatRevision === chatRevision ? '已保存配置未变化。' : '已读取最新配置，请在对话服务列表上方核对。')
    } catch {
      setSavedNote('读取失败，当前表单已保留，请稍后重试。')
    } finally {
      setCheckingChat(false)
    }
  }

  const adoptChat = () => {
    if (!chatComparison || (dirty && !window.confirm('使用已查回的配置替换对话表单？本窗口未保存的对话设置和新密钥将被清除。'))) return
    setSavedRows(previous => ({ ...previous, chat: chatComparison.rows }))
    setChatRows(chatComparison.rows)
    setChatRevision(chatComparison.revision)
    setChatComparison(undefined)
    setSavedNote('已载入查回的对话配置。')
    setSavedChannel('chat')
    setSelftest(null)
    setModelLists({})
    setOpenDd({})
    setLocalAgentsCheck(check => check + 1)
  }

  const saveCurrent = useCallback(async () => {
    setSavedChannel(chan)
    setSelftest(null)
    setSelftestNote('')
    const rows = chan === 'chat' ? chatRows : chan === 'transcribe' ? transRows : (mediaRows[chan] || [])
    const payload = rows
      .filter(r => r.slot)
      .map(r => ({
        slot: r.slot as string,
        name: r.slot === 'custom' ? r.name.trim().toLowerCase() : '',
        // 后端在这些字段里塞的是展示占位（'官方'/'（未配置）'/'本机'/'—'），不是真值：
        // 原样回传会被后端的 Base URL 校验打成 400，导致该行永远保存不了。
        model: PLACEHOLDERS.has(r.model) ? '' : r.model,
        baseUrl: PLACEHOLDERS.has(r.baseUrl) ? '' : r.baseUrl,
        key: r.keyNew || '',
        key2: r.keyNew2 || '',
        primary: r.role === '主',
        // 协议只对自定义供应商有意义；其余行后端不读这个字段
        protocol: r.slot === 'custom' ? (r.protocol || 'openai') : undefined,
        thinking: r.slot === 'custom' ? r.thinking : undefined,
        imageInput: chan === 'chat' && harness === 'dsh' && r.slot === 'custom' ? r.imageInput : undefined,
        thinkingFormat: r.slot === 'custom' && r.thinking && (!r.protocol || r.protocol === 'openai')
          ? (r.thinkingFormat || undefined) : undefined,
      }))
    if (!payload.length && harness !== 'dsh') {
      setSavedNote('当前通道没有可保存的配置')
      return
    }
    setSaving(true)
    setSavedNote('')
    try {
      const narrator = chan === 'speech' && !narratorVoiceLocked && narratorVoiceId.trim() !== savedNarratorVoice
        ? narratorVoiceId.trim() : undefined
      const revision = chan === 'chat' && harness === 'dsh' ? chatRevision : undefined
      const save = () => saveModelConfig(chan, payload, narrator, revision)
      const d = await (harness === 'dsh' ? save() : fetchWithRetry(save, 3, 20000))
      // The response includes every channel. Apply only the submitted one to preserve other drafts.
      const saved = d.channels[chan]?.rows || []
      setSavedRows(previous => ({ ...previous, [chan]: saved }))
      if (chan === 'chat') {
        setChatRows(saved)
        setChatRevision(d.chatRevision)
        setChatComparison(undefined)
      } else if (chan === 'transcribe') setTransRows(saved)
      else setMediaRows(previous => ({ ...previous, [chan]: saved }))
      if (chan === 'speech') {
        setNarratorVoiceId(d.channels.speech?.narratorVoiceId ?? '')
        setSavedNarratorVoice(d.channels.speech?.narratorVoiceId ?? '')
        setNarratorVoiceLocked(d.channels.speech?.narratorVoiceLocked ?? false)
      }
      setSavedNote(d.note ? `已保存 · ${d.note}` : '已保存')
      if (chan === 'chat' && harness === 'dsh') setLocalAgentsCheck(check => check + 1)
      void refreshEnv()
    } catch (e) {
      setSavedNote(e instanceof Error && e.message.includes('尚未确认') ? e.message
        : e instanceof Error ? `保存失败：${e.message}` : '保存失败')
    } finally {
      setSaving(false)
    }
  }, [chan, chatRows, chatRevision, transRows, mediaRows, refreshEnv, harness, narratorVoiceId, savedNarratorVoice,
    narratorVoiceLocked, setSelftestNote, setSavedNote, setChatRows, setTransRows, setMediaRows, setNarratorVoiceId])

  const close = () => {
    if (busy || (dirtyNames.length && !window.confirm(`${dirtyNames.join('、')}有未保存的修改。放弃修改并关闭设置？`))) return false
    modal.current?.close()
    onClose()
    return true
  }

  useLayoutEffect(() => {
    const element = modal.current
    element?.showModal()
    return () => element?.close()
  }, [])

  useLayoutEffect(() => {
    if (directory && window.matchMedia('(max-width: 768px)').matches) {
      modal.current?.querySelector<HTMLElement>(`[data-page="${page}"]`)?.focus()
    } else {
      title.current?.focus({ preventScroll: true })
    }
  }, [directory, page])

  const scrollPositions = useRef(new Map<Page, number>())
  const navigate = (target: Page) => {
    if (content.current && content.current.clientHeight) scrollPositions.current.set(page, content.current.scrollTop)
    setDirectorySearch('')
    setFilterModel('')
    setFocusModel('')
    if (target !== page && (target === 'env' || target === 'transcribe')) {
      setEnvLoading(true)
      setEnvError('')
    }
    setPage(target)
    setDirectory(false)
    setVisited(previous => new Set([...previous, target]))
    setOpenDd({})
  }
  useLayoutEffect(() => {
    if (content.current) content.current.scrollTop = scrollPositions.current.get(page) ?? 0
  }, [page, directory])

  // 本地兜底 whisper：从环境工具状态推出来（fw + 模型都在才算就绪）
  const fw = tools.find(t => t.id === 'fw')
  const modelTool = tools.find(t => t.id === 'model')
  const localReady = fw?.state === 'ok' && modelTool?.state === 'ok'
  const localStatus = envLoading ? '正在检测本地转写'
    : envError ? '本地转写状态未确认'
      : localReady ? '本地转写已就绪'
        : fw?.state === 'ok' ? '缺本地转写模型'
          : modelTool?.state === 'ok' ? '缺本地转写组件'
            : tools.length ? '缺本地转写组件和模型'
              : '等待检测'
  const localRow: ModelRow = {
    order: 2, name: '本机转写', sub: '无需密钥', type: 'local',
    model: 'faster-whisper', baseUrl: '本机', keyMasked: '—', role: '备',
    result: localStatus,
  }

  const resultText = (row: ModelRow): { text: string; cls: string } => {
    const st = selftest?.channel === chan && !dirty && row.baseUrl && row.baseUrl !== '—' ? selftest.byBase[row.baseUrl] : undefined
    if (st) return st.ok ? { text: `✓ ${st.ms}ms`, cls: 'good' } : { text: '连接失败', cls: 'bad' }
    if (row.localKeyless) return { text: '本机免密', cls: 'good' }
    if (row.result.includes('已就绪') || row.result.includes('已配置')) return { text: row.result, cls: 'good' }
    if (row.result.includes('缺') || row.result.includes('未装')) return { text: row.result, cls: 'warn-text' }
    return { text: row.result, cls: '' }
  }

  const SLOT_EDIT: Record<string, { model: boolean; base: boolean }> = {
    'direct-api': { model: true, base: true },
    openai: { model: true, base: true },
    relay: { model: true, base: true },
    // anthropic 也要能改 Base URL：官方直连之外，中转站/自建网关/兼容代理都靠它
    // （后端 _SLOT_ENV_KEYS 已含 anthropic，改地址必须重填 Key 那道闸同样生效）。
    anthropic: { model: true, base: true },
    siliconflow: { model: true, base: true },
    custom: { model: true, base: true },
  }

  const addProvider = (local = false) => {
    setChatRows(rs => [...rs, {
      slot: 'custom', order: 0, name: local ? 'ollama' : '', sub: '自定义', type: 'openai',
      model: '', baseUrl: local ? OLLAMA_ADDRESS : '', keyMasked: '', role: '备', result: '待保存',
      thinking: false, thinkingFormat: 'openai',
    }])
  }

  const setPrimaryRow = (i: number) =>
    setChatRows(rs => rs.map((r, j) => (r.slot ? { ...r, role: j === i ? '主' : '备' } : r)))

  const removeRow = (i: number) => {
    // 删行后整体索引前移一位：把该通道的会话态键同步平移，
    // 否则「已拉取/错误」标记会错挂到别行上。localStorage 缓存按 baseUrl，不受影响。
    const shiftBoardKeys = (board: string) => {
      const prefix = `${board}#`
      const shift = <T,>(rec: Record<string, T>): Record<string, T> => {
        const next: Record<string, T> = {}
        for (const [key, val] of Object.entries(rec)) {
          if (!key.startsWith(prefix)) { next[key] = val; continue }
          const idx = Number(key.slice(prefix.length))
          if (Number.isNaN(idx)) { next[key] = val; continue }
          if (idx === i) continue                 // 被删行的状态随之丢弃
          next[prefix + (idx > i ? idx - 1 : idx)] = val
        }
        return next
      }
      setModelLists(shift)
      setOpenDd({})
    }
    shiftBoardKeys('chat')
    setChatRows((rs) => {
      const gone = rs[i]
      const left = rs.filter((_, j) => j !== i)
      if (gone && gone.role === '主') {
        const first = left.findIndex(r => r.slot)
        if (first >= 0) left[first] = { ...left[first], role: '主' }
      }
      return left
    })
  }

  const updateRow = (
    setRows: Dispatch<SetStateAction<ModelRow[]>>,
    i: number,
    patch: Partial<ModelRow>,
  ) => setRows(rs => rs.map((r, j) => {
    if (j !== i) return r
    const changedRoute = (patch.model !== undefined && patch.model !== r.model)
      || (patch.protocol !== undefined && patch.protocol !== r.protocol)
      || (patch.baseUrl !== undefined && patch.baseUrl !== r.baseUrl)
    const changedLocal = r.localKeyless && (changedRoute || patch.name !== undefined || patch.keyNew !== undefined)
    return { ...r, ...(changedRoute ? { imageInput: null } : {}),
      ...(changedLocal ? { localKeyless: false, result: '待保存' } : {}), ...patch }
  }))

  const updateMediaRow = (ch: string, i: number, patch: Partial<ModelRow>) =>
    setMediaRows(m => ({ ...m, [ch]: (m[ch] || []).map((r, j) => (j === i ? { ...r, ...patch } : r)) }))

  const setMediaPrimary = (ch: string, i: number) =>
    setMediaRows(m => ({ ...m, [ch]: (m[ch] || []).map((r, j) => ({ ...r, role: j === i ? '主' : '备' })) }))

  const mediaOk = (ch: string) => (mediaRows[ch] || []).some(r => r.result === '已配置')
  const mediaStatus = (ch: string, ready: string) => {
    if (modelLoading) return '读取中…'
    if (modelErr) return '读取失败'
    return mediaOk(ch) ? ready : '未配置'
  }

  const cachedListFor = (r: ModelRow, board: string) => {
    const key = cacheKeyFor(r, board)
    if (!key) return undefined
    const hit = modelCache[key]
    return hit && hit.fetchedAt > weekAgo && hit.models.length ? hit : undefined
  }

  const renderBoard = (
    rows: ModelRow[],
    ops?: {
      onRow?: (i: number, patch: Partial<ModelRow>) => void
      onPrimary?: (i: number) => void
      onRemove?: (i: number) => void
      media?: boolean
    },
    board = 'chat',
  ) => {
    // 每行的会话态键：通道#行号 —— 不同通道/删除行后错位不再互相污染（见 modelLists 注释）
    const k = (i: number) => `${board}#${i}`
    if (!rows.length) return null
    const primary = rows.findIndex(row => row.role === '主' && row.slot)
    const firstEditable = rows.findIndex(row => row.slot)
    return <div className="connection-list" key={board}>
      {rows.map((r, i) => {
        const rowKey = k(i)
        const rowModels = modelLists[rowKey]
        const modelList = rowModels?.endpoint === cacheKeyFor(r, board) ? rowModels : undefined
        const models = modelList?.models.length ? modelList.models : cachedListFor(r, board)?.models || []
        const editable = SLOT_EDIT[r.slot || ''] || (ops?.media && r.slot
          ? { model: r.modelEditable !== false, base: r.baseEditable !== false } : undefined)
        const direct = r.slot === 'direct-api'
        const custom = r.slot === 'custom'
        const local = selectedHarness === 'dsh' && custom && r.name === 'ollama' &&
          (r.protocol || 'openai') === 'openai' && r.baseUrl.trim().replace(/\/+$/, '') === OLLAMA_ADDRESS
        const changed = r.slot && JSON.stringify(savedRows[chan]?.[i]) !== JSON.stringify(r)
        const status = changed ? { text: '待保存', cls: '' } : resultText(r)
        const update = (patch: Partial<ModelRow>) => {
          setSavedNote('')
          setSelftestNote('')
          ops?.onRow?.(i, patch)
        }
        const name = direct ? '对话服务' : r.name || '新服务商'
        const expanded = direct || (custom && r.result === '待保存') || (!ready && i === (primary < 0 ? firstEditable : primary))
        const term = filterModel === rowKey ? r.model.trim().toLocaleLowerCase() : ''
        const choices = [...new Set(models)].filter(model=>model.toLocaleLowerCase().includes(term))
        const showMenu = !!openDd[rowKey] && models.length > 0
        function showModels(trigger: HTMLElement, keyboard = false) {
          if (!trigger.parentElement) return
          setWeekAgo(Date.now() - 7 * 24 * 3600 * 1000)
          setFocusModel(keyboard ? rowKey : '')
          setOpenDd({ [rowKey]: trigger.parentElement })
        }
        return <details className="connection" key={rowKey} open={expanded}>
          <summary>
            <IconChevron size={16} />
            <span className="connection-name">
              <strong>{name}</strong>
              {!direct && r.role === '主' && ops?.onPrimary && <span className="connection-primary">主通道</span>}
              {r.model && !PLACEHOLDERS.has(r.model) && <span className="connection-model">{r.model}</span>}
            </span>
            <span className={`connection-result ${status.cls}`}>{direct && status.text === '缺配置' ? '待填写' : status.text.replace('缺 key', '缺少密钥')}</span>
          </summary>
          <div className="connection-body">
            {custom ? <div className="connection-pair">
              <label>服务商
                <input className="sm-field" value={r.name} placeholder="名称" autoCapitalize="none" spellCheck={false}
                  onChange={e => update({ name: e.target.value.toLowerCase() })} />
              </label>
              <div className="connection-field">
                <span>接口协议</span>
                <SettingsSelect label="接口协议" value={r.protocol || 'openai'}
                  options={[{ value: 'openai', label: 'Chat Completions' },
                    ...(selectedHarness === 'dsh' ? [{ value: 'responses', label: 'OpenAI Responses' }] : []),
                    { value: 'anthropic', label: 'Anthropic Messages' }]}
                  onChange={(protocol) => {
                    update({ protocol })
                    setModelLists(({ [rowKey]: _old, ...rest }) => rest)
                    setOpenDd({})
                  }} />
              </div>
            </div> : direct ? <p className="connection-hint">填写服务商提供的模型名和服务地址。保存后，测试连接可检查模型目录是否可用。</p>
              : !ops?.media && <p className="connection-hint">{[r.sub, r.type].filter(Boolean).join(' · ')}</p>}
            {editable?.model ? <div className="connection-field">
              <label htmlFor={`model-${rowKey}`}>模型{(direct || r.modelOptional === false) && '（必填）'}</label>
              <span className="connection-fetch">
                <input className="sm-field" id={`model-${rowKey}`} value={PLACEHOLDERS.has(r.model) ? '' : r.model}
                  autoCapitalize="none" spellCheck={false}
                  placeholder={direct || custom || r.modelOptional === false ? '模型名' : '使用默认模型'}
                  onChange={(e) => {
                    update({ model:e.target.value })
                    setFilterModel(rowKey)
                    if (models.length) showModels(e.currentTarget)
                  }}
                  role="combobox" aria-autocomplete="list" aria-expanded={showMenu}
                  aria-controls={showMenu ? `models-${rowKey}` : undefined}
                  onClick={(e) => { if (models.length) {setFilterModel('');showModels(e.currentTarget)} }}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing || e.key !== 'ArrowDown' || !models.length) return
                    e.preventDefault()
                    showModels(e.currentTarget, true)
                  }} />
                <button className="sm-btn" type="button" disabled={modelList?.loading}
                  onClick={(e) => { setFilterModel(''); showModels(e.currentTarget); void pullModels(rowKey, r, board) }}>
                  {modelList?.loading ? '拉取中…' : models.length ? '重新拉取' : '拉取模型'}
                </button>
                {showMenu && <OptionsDropdown id={`models-${rowKey}`} anchor={openDd[rowKey]}
                  items={choices.map(value => ({ value, label: value }))} current={r.model}
                  focusOptions={focusModel===rowKey} emptyHint="列表中无匹配项，可继续手填模型名"
                  onPick={(model) => { update({ model }); setOpenDd({}); openDd[rowKey]?.querySelector('input')?.focus() }}
                  onClose={() => setOpenDd({})} />}
              </span>
              {!!models.length&&<span className="connection-hint">已读取 {models.length} 个模型 · 输入筛选，按 ↓ 选择，或直接填写型号</span>}
              {modelList?.err && <span className="connection-error" role="alert">{modelList.err}</span>}
            </div> : r.model && !PLACEHOLDERS.has(r.model) && <p className="connection-readonly"><span>模型</span>{r.model}</p>}
            {editable?.base ? <label>服务地址{(direct || r.baseOptional === false) && '（必填）'}
              <input className="sm-field" aria-label="服务地址" value={PLACEHOLDERS.has(r.baseUrl) ? '' : r.baseUrl}
                inputMode="url" autoCapitalize="none" spellCheck={false}
                placeholder={direct || custom || r.baseOptional === false ? 'https://…' : '使用默认地址'}
                onChange={e => update({ baseUrl: e.target.value })} />
            </label> : r.baseUrl && !PLACEHOLDERS.has(r.baseUrl) && <p className="connection-readonly"><span>服务地址</span>{r.baseUrl}</p>}
            {editable ? <>
              <label>访问密钥{direct && '（服务商免密时可留空）'}
                <input type="password" className="sm-field" aria-label="访问密钥" autoComplete="new-password"
                  value={r.keyNew || ''} placeholder={r.keyMasked || (local ? '本机免密' : '访问密钥')}
                  onChange={e => update({ keyNew: e.target.value })} />
                {local && !r.keyMasked && !r.keyNew && <span className="connection-hint">本机 Ollama 可留空密钥，保存后生效</span>}
                {r.keyMasked && !r.keyNew && <span className="connection-hint">仅原地址可沿用已存密钥。更换地址后，请先填写新密钥再拉取模型或保存。</span>}
              </label>
              {r.key2Label && <label>{r.key2Label}
                <input type="password" className="sm-field" autoComplete="new-password"
                  value={r.keyNew2 || ''} placeholder={r.key2Masked || r.key2Label}
                  onChange={e => update({ keyNew2: e.target.value })} />
              </label>}
            </> : r.keyMasked && r.keyMasked !== '—' && <p className="connection-readonly"><span>访问密钥</span>{r.keyMasked}</p>}
            {custom && <details className="settings-advanced"><summary>模型能力与格式</summary><div className="connection-options">
              <label><input type="checkbox" checked={r.thinking === true}
                onChange={e => update({ thinking: e.target.checked })} />支持深度思考</label>
              {selectedHarness === 'dsh' && chan === 'chat' && (
                <label title="图片将由所选对话服务处理，请先确认模型支持图片输入">
                  <input type="checkbox" checked={r.imageInput === true}
                    onChange={e => update({ imageInput: e.target.checked })} />接收图片
                  {r.imageInput == null && <span className="connection-hint">（请先核对当前地址与模型的识图能力）</span>}
                </label>
              )}
              {r.thinking && (!r.protocol || r.protocol === 'openai') && <div className="connection-field">
                <span>思考格式</span>
                <SettingsSelect label={`${name}思考格式`} value={r.thinkingFormat || ''}
                  options={[{ value: '', label: '保留现有 / 自动' },
                    ...['OpenAI', 'DeepSeek', 'OpenRouter', 'Together', 'Qwen', 'Qwen chat template', 'ZAI'].map((label, j) => ({
                      label, value: ['openai', 'deepseek', 'openrouter', 'together', 'qwen', 'qwen-chat-template', 'zai'][j],
                    }))]}
                  onChange={thinkingFormat => update({ thinkingFormat })} />
              </div>}
            </div></details>}
            {!direct && r.slot && ops?.onPrimary && <div className="connection-role">
              <label><input type="radio" name={`primary-${board}`} checked={r.role === '主'}
                onChange={() => ops.onPrimary?.(i)} />{r.role === '主' ? '主通道' : '设为主通道'}</label>
              {custom && ops.onRemove && <button className="sm-btn sm-btn--ghost" type="button"
                title="删除该供应商" onClick={() => { setSavedNote(''); ops.onRemove?.(i) }}>移除服务商</button>}
            </div>}
          </div>
        </details>
      })}
    </div>
  }

  const inspectLocal = harness === 'dsh' && selectedHarness === 'dsh'
  const selectedCli = inspectLocal ? localAgents.find(agent => agent.selected) : undefined
  const localPrimary = !!selectedCli
  const cliStatus = inspectLocal && localAgentsLoading ? '检查本机工具…'
    : inspectLocal && localAgentsErr ? '本机工具待核实'
      : selectedCli?.startupStatus === 'unavailable' ? '本机工具不可用'
        : selectedCli?.startupStatus === 'reapply' ? '本机工具需重新应用' : ''
  const cliBadge = localAgentsLoading ? '检查中' : localAgentsErr ? '待核实'
    : selectedCli?.startupStatus === 'unavailable' ? '不可用' : '需重设'
  const chatStatus = chatRows.some(row => row.localKeyless || row.result === '已配置')
    ? '已配置' : chatRows.some(row => row.result === '待保存') ? '待保存' : '未配置'
  const chatOk = chatStatus === '已配置'
  const transOk = transRows.some(row => row.result.includes('已配置'))

  const supportsProviders = ['api', 'openclaw', 'dsh'].includes(selectedHarness)
  const preview = harness !== selectedHarness
  const keywords:Partial<Record<Page,string>> = {
    chat:'模型 API 密钥 服务商 Ollama OpenAI Responses Anthropic 写作 CLI',
    transcribe:'识别 字幕 whisper', speech:'语音 合成 音色', image:'图片 图像 封面',
    search:'搜索 网络 资料', radar:'线索 客户', runtime:'DSH Claude Code Codex Agent 执行器',
    health:'备份 恢复 对账 任务 账单 费用 并发', budget:'调用 额度', env:'工具 依赖 安装 FFmpeg Python',
    more:'代理 连接 检测 测试 网关 重启 doctor ping',
    about:'版本 上游 许可 授权 源码 开源 DSH Easel MIT Apache 2.0 Apache-2.0 第三方 署名',
  }
  const terms = directorySearch.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  const results = GROUPS.map(group=>({
    ...group,
    pages:group.pages.filter((item)=>{
      if(item.id==='budget'&&harness!=='dsh')return false
      const haystack = [group.title,item.label,item.id,keywords[item.id],dirtyPages.has(item.id)?'未保存':''].join(' ').toLocaleLowerCase()
      return terms.every(term=>haystack.includes(term))
    }),
  })).filter(group=>group.pages.length)
  const toolName = (id: string) => tools.find(tool => tool.id === id)?.name ?? '所选工具'
  const heading = GROUPS.map(group => group.pages.find(item => item.id === page)).find(Boolean)?.label
  const ready = chan === 'chat' ? (!cliStatus && (chatOk || localPrimary)) : chan === 'transcribe' ? transOk || localReady : mediaOk(chan)
  const status = chan === 'chat' ? cliStatus || (localPrimary ? '本机主模型' : chatStatus)
    : chan === 'transcribe' ? transOk ? '在线服务已配置' : localStatus
      : mediaStatus(chan, '已配置')
  const directChat = chan === 'chat' && selectedHarness === 'api'
  const missingFields = directChat && chatRows.some(row => !row.model.trim() || !row.baseUrl.trim())
  const failedChat = directChat && !dirty && selftest?.channel === 'chat' &&
    Object.values(selftest.byBase).some(result => !result.ok)
  const activeSaveNote = savedChannel === chan ? savedNote : ''
  const activeTestNote = selftest?.channel === chan && !dirty ? selftestNote : ''
  const canSave = !!rowsByChannel[chan]?.some(r => r.slot) || (chan === 'chat' && dirty && harness === 'dsh')
  const actionNote = activeSaveNote || activeTestNote
  const hasSelftest = chan === 'chat' || chan === 'transcribe'
  const showChatCheck = chan === 'chat' && harness === 'dsh' && !preview
  const showServiceActions = hasSelftest && canSave || !!actionNote || showChatCheck || dirty
  const add = (local: boolean) => {
    setSavedNote('')
    addProvider(local)
    requestAnimationFrame(() => {
      const row = content.current?.querySelector<HTMLDetailsElement>('.connection:last-child')
      if (!row) return
      row.open = true
      row.scrollIntoView({ block: 'nearest' })
      row.querySelectorAll('input')[local ? 1 : 0]?.focus({ preventScroll: true })
    })
  }

  return (
    <dialog className="settings-overlay settings-dialog" ref={modal} aria-label="设置"
      onKeyDown={cycleDialogFocus}
      onCancel={(event) => { event.preventDefault(); close() }}
      onClick={(event) => { if (event.target === event.currentTarget) close() }}>
      <div className={`settings-layout ${directory ? 'show-directory' : 'show-detail'}`}>
        <button className="settings-close sm-btn sm-btn--ghost" type="button" disabled={busy}
          onClick={close} title="关闭设置（Esc）" aria-description="关闭设置" aria-keyshortcuts="Escape">✕</button>
        <aside className="settings-directory">
          <h2>工作台通用设置</h2>
          <label className="settings-find">
            <IconSearch size={16}/>
            <input type="search" className="sm-field" aria-label="搜索设置" placeholder="搜索设置" value={directorySearch}
              onChange={e=>setDirectorySearch(e.target.value)} onKeyDown={(e)=>{
                if(e.nativeEvent.isComposing)return
                if(e.key==='Escape'&&directorySearch){e.preventDefault();e.stopPropagation();setDirectorySearch('')}
                if(e.key==='Enter'&&results.length===1&&results[0].pages.length===1){e.preventDefault();navigate(results[0].pages[0].id)}
                if(e.key==='ArrowDown'){e.preventDefault();modal.current?.querySelector<HTMLButtonElement>('button[data-page]')?.focus()}
              }}/>
          </label>
          <nav aria-label="设置目录">
            {!results.length&&<p className="settings-find-empty" role="status">没有匹配的设置</p>}
            {results.map(group => <section key={group.title}>
              <h3>{group.title}</h3>
              {group.pages.map(({ id, label, icon: Icon }) => {
                if (id === 'budget' && harness !== 'dsh') return null
                const detail = dirtyPages.has(id) ? '未保存'
                  : id === 'env' ? total ? `${okCount}/${total}` : warnings.length ? '有提示' : ''
                    : id === 'chat' && !modelLoading && !modelErr && supportsProviders
                      ? cliStatus || (localPrimary ? '本机工具' : chatStatus) : ''
                const cliDetail = id === 'chat' && !!cliStatus && detail === cliStatus
                return <button key={id} type="button" data-page={id} aria-label={label}
                  aria-description={cliDetail ? cliStatus : undefined}
                  aria-current={id === page ? 'page' : undefined} onClick={() => navigate(id)}>
                  <Icon size={17} />
                  <span>{label}</span>
                  {detail && <small title={cliDetail ? cliStatus : undefined}>
                    {cliDetail ? cliBadge : detail}
                  </small>}
                  <IconChevron className="settings-next" size={16} />
                </button>
              })}
            </section>)}
            {!terms.length&&versionCheck}
          </nav>
        </aside>
        <section className="settings-detail" aria-labelledby="settings-heading">
          <header className="settings-heading">
            <button className="sm-btn sm-btn--ghost settings-back" type="button" aria-label="返回设置目录"
              onClick={() => {
                if (content.current) scrollPositions.current.set(page, content.current.scrollTop)
                setOpenDd({})
                setDirectory(true)
              }}><IconChevron size={18} /></button>
            <h2 id="settings-heading" ref={title} tabIndex={-1} className="tab active">{heading}</h2>
          </header>
          <div className="settings-content" ref={content}>
            {sec === 'about' && <Suspense fallback={<div className="settings-loading" role="status">正在读取随包声明…</div>}>
              <AboutSettings />
            </Suspense>}
            {sec === 'health' && <WorkRunHealth close={close} busy={busy}/>}
            <div hidden={sec !== 'runtime'}>
              <HarnessSettings onChange={setHarness} onSelect={setSelectedHarness} onDirty={setRuntimeDirty}
                onBusy={setRuntimeBusy} onError={setRuntimeError}

                blockSwitch={testing || checkingChat || !!dirtyChannels.length || budgetDirty || !!Object.keys(laModels).length ||
                  saving || budgetBusy || !!enabling} />
            </div>
            {visited.has('budget') && harness === 'dsh' && <div hidden={sec !== 'budget'}>
              <DshToolBudgetSettings onDirty={setBudgetDirty} onBusy={setBudgetBusy}
                onRestart={() => void restartService(async () => !(await fetchDshToolBudget()).restartRequired)}
                restarting={restartBusy} />
              {restartMsg && <div role="status">{restartMsg}</div>}
            </div>}
            {sec === 'model' && <section className="settings-model" key={chan}>
              {runtimeError ? <div role="alert" className="settings-message">
                {runtimeError}
                <button className="sm-btn" type="button" onClick={() => navigate('runtime')}>查看运行环境</button>
              </div> : modelLoading ? <div role="status" className="settings-loading"><span className="spin" /> 正在读取配置…</div>
                : modelErr ? <div role="alert" className="settings-message">
                  <strong>暂时无法读取服务配置</strong>
                  <p>{modelErr.includes('DSH') ? '请检查本机服务是否已启动，然后重新读取。' : modelErr}</p>
                  <div className="sm-actions">
                    <button className="sm-btn" type="button" onClick={() => setModelReload(n => n + 1)}>重新读取</button>
                    <button type="button" className="sm-btn sm-btn--ghost" onClick={() => navigate('more')}>检查服务连接</button>
                  </div>
                </div> : chan === 'chat' && !supportsProviders ? <div className="settings-message">
                  当前对话的模型和登录由运行环境管理。
                  <button className="sm-btn" type="button" onClick={() => navigate('runtime')}>配置运行环境</button>
                </div> : <>
                  <div className="connection-overview">
                    <span className={`connection-status ${ready && !dirty && !failedChat ? 'ready' : ''}`}>{dirty ? '待保存' : failedChat ? '请检查连接' : status}</span>
                    {chan === 'chat' && selectedHarness !== 'api' && <span>{selectedCli?.label || chatRows.find(row => row.role === '主')?.name}</span>}
                    {chan === 'transcribe' && <span>优先使用自带字幕，其次使用在线服务，再使用本地转写。连接测试只查模型目录，转写效果请用短录音核对。</span>}
                    {chan === 'chat' && <button type="button" className="sm-btn sm-btn--ghost" onClick={() => navigate('runtime')}>
                      运行环境<IconChevron size={14} /></button>}
                  </div>
                  {preview && <p className="settings-message">正在预览 {selectedHarness}，请先在运行环境中保存切换。</p>}
                  {showChatCheck && chatComparison && <section className="settings-message" aria-label="已保存的对话配置">
                    <strong>已保存的主模型 {chatComparison.primary || '未指定'}</strong>
                    {chatComparison.rows.map(row => <div key={row.name} style={{ overflowWrap: 'anywhere' }}>
                      {row.name} · {row.model} · {row.protocol} · {row.baseUrl} · {row.result} · {row.keyMasked || '未存密钥'}
                    </div>)}
                    <p>下方保留本窗口的修改。载入后，请基于最新配置重新编辑。</p>
                    <button type="button" className="sm-btn" disabled={busy || testing} onClick={adoptChat}>
                      载入已保存配置
                    </button>
                  </section>}
                  <fieldset disabled={saving || checkingChat || testing || preview || runtimeBusy || !!enabling}
                    onChange={() => { setSavedNote(''); setSelftestNote('') }}
                    className="connection-fields">
                    {chan === 'chat' && <>
                      {!chatRows.length && selectedHarness !== 'api' && <div className="connection-empty">
                        <h3>{localPrimary ? '添加在线服务商' : '连接对话服务'}</h3>
                        <p>{!localPrimary && banner ? banner : '添加服务商后，填写模型和服务地址。选择主通道后保存。'}</p>
                      </div>}
                      {renderBoard(chatRows, { onRow: (i, p) => updateRow(setChatRows, i, p), onPrimary: setPrimaryRow, onRemove: removeRow }, 'chat')}
                      {selectedHarness !== 'api' && <div className="connection-add">
                        <button type="button" className={chatRows.length ? 'sm-btn' : 'sm-btn sm-btn--primary'}
                          onClick={() => add(false)}><IconPlus size={16} />添加服务商</button>
                        {selectedHarness === 'dsh' && !chatRows.some(r => r.name === 'ollama') &&
                          <button type="button" className="sm-btn sm-btn--ghost" onClick={() => add(true)}>添加本机 Ollama</button>}
                      </div>}
                      {selectedHarness === 'api' && <p className="foot-note">仅聊天模式支持文字问答和文本附件，不能代你操作文件、浏览器或发布内容。</p>}
                      {chatRows.length > 0 && !chatRows.some(r => r.role === '主') && selectedHarness !== 'api' &&
                        <p className="foot-note">选择「设为主通道」后保存，才能在对话中使用该服务商。</p>}
                    </>}
                    {chan === 'transcribe' && <>
                      {renderBoard([...transRows, localRow], { onRow: (i, p) => updateRow(setTransRows, i, p) }, 'transcribe')}
                      {!localReady && <button className="sm-btn" type="button" onClick={() => navigate('env')}>查看环境安装</button>}
                    </>}
                    {chan !== 'chat' && chan !== 'transcribe' && <>
                      {renderBoard(mediaRows[chan] || [], {
                        onRow: (i, p) => updateMediaRow(chan, i, p),
                        onPrimary: chan === 'image' ? undefined : i => setMediaPrimary(chan, i),
                        media: true,
                      }, chan)}
                      {!mediaRows[chan]?.length && <p className="foot-note">当前运行环境未提供此服务的配置。</p>}
                      {chan === 'speech' && <div className="connection-voice">
                        <label>默认云端旁白音色 ID
                          <input className="sm-field" value={narratorVoiceId}
                            disabled={narratorVoiceLocked} maxLength={240}
                            onChange={event => setNarratorVoiceId(event.target.value)} />
                        </label>
                        <p className="foot-note">{narratorVoiceLocked ? '音色由启动环境指定。' : '留空恢复默认音色。视频制作也可使用本地 VoxCPM 或 edge-tts。'}</p>
                      </div>}
                      {chan !== 'image' && mediaRows[chan]?.length > 1 && <p className="foot-note">仅使用主通道，不会自动切换到备用服务商。</p>}
                    </>}
                  </fieldset>
                  {chan === 'chat' && harness === selectedHarness && (harness === 'openclaw' || harness === 'dsh') && (() => {
                    const dsh = harness === 'dsh'
                    const shown = localAgents.filter(a => a.installed || (dsh && (a.configured || a.selected)))
                    return (
                      <details className="connection-local" open={localPrimary}>
                        <summary><IconChevron size={16} />本机对话工具<span>{shown.length} 项</span></summary>
                        <div className="la-head">
                          本机工具状态
                          <button type="button" className="btn btn-sm" disabled={localAgentsLoading || busy || testing}
                            onClick={() => setLocalAgentsCheck(check => check + 1)}>重新检查</button>
                        </div>
                        {dsh && <div className="foot-note">接入前请先在本机工具登录。接入后发送一条消息，确认模型能正常回复。</div>}
                        {localAgentsLoading && <div className="foot-note" role="status">正在检查本机工具…</div>}
                        {localAgentsErr && <div className="foot-note" role="alert">本机工具检查失败。{dsh ? '请在网络与网关中检查本机服务。' : '请重新检查本机工具。'}</div>}
                        {!localAgentsLoading && !localAgentsErr && !shown.length &&
                            <div className="foot-note">未找到可用的本机工具。可接入 Claude Code 或 Gemini CLI，也可以添加在线服务商。</div>}
                        {!localAgentsErr && shown.map((a) => {
                          const savedModel = a.selectedModel || (dsh && a.configured ? a.models?.[0]?.id ?? '' : '')
                          const model = laModels[a.id] ?? savedModel
                          return (
                            <div className="la-row" key={a.id}>
                              <span className="la-name">{a.label}</span>
                              <span className={`la-state ${a.configured ? 'ok' : a.supported ? 'todo' : 'na'}`}>
                                {a.selected ? '当前主模型' : a.configured ? '已接入' : a.supported ? '可接入' : '暂不支持'}
                              </span>
                              <span className="la-act">
                                {dsh && !a.supported && savedModel && <small>{savedModel}</small>}
                                {a.supported && dsh && (
                                  <input className="la-model" disabled={busy} aria-label={`${a.label}模型`}
                                    placeholder="使用工具默认模型" value={model}
                                    onChange={event => setLaModels(m => ({ ...m, [a.id]: event.target.value }))} />
                                )}
                                {a.supported && !dsh && ((a.models?.length ?? 0) > 0 || !!savedModel) && (
                                  <SettingsSelect className="la-model" disabled={busy} label={`${a.label}模型`} value={model}
                                    options={[{ value: '', label: '默认模型' },
                                      ...(savedModel && !a.models?.some(item => item.id === savedModel)
                                        ? [{ value: savedModel, label: savedModel }] : []),
                                      ...(a.models ?? []).map(m => ({ value: m.id, label: m.name }))]}
                                    onChange={value => setLaModels(m => ({ ...m, [a.id]: value }))} />
                                )}
                                {a.supported && (
                                  <button className="btn btn-sm" disabled={localAgentsLoading || busy || testing}
                                    title={dsh ? '将本机工具设为对话主模型' : '将本机工具设为 OpenClaw 主模型'}
                                    onClick={() => void doEnableAgent(a.id, model)}
                                  >{enabling === a.id ? '接入中…' : a.configured ? '应用模型' : '一键接入'}</button>
                                )}
                              </span>
                              <span className="la-hint">
                                {dsh && !localAgentsLoading && a.startupStatus === 'ready' && '本机启动检查通过。'}
                                {dsh && !localAgentsLoading && a.startupStatus === 'reapply' &&
                                    '需要重新应用。当前安装与已保存的启动配置不一致，请应用模型后重新检查。'}
                                {dsh && !localAgentsLoading && a.startupStatus === 'unavailable' && '本机启动不可用。'}
                                {' '}{serviceMessage(a.loginHint, '')}
                              </span>
                            </div>
                          )
                        })}
                        {localAgentNote && <div className="foot-note" role="status">{localAgentNote}</div>}
                      </details>
                    )
                  })()}
                </>}
            </section>}
            {visited.has('search') && <div hidden={sec !== 'search'}><SearchToolSettings onDirty={setSearchDirty} onBusy={setSearchBusy} /></div>}
            {visited.has('radar') && <div hidden={sec !== 'radar'}><RadarSettings onDirty={setRadarDirty} onBusy={setRadarBusy} /></div>}
            {sec === 'env' && (
              <section className="st-sec active">
                {warnings.length > 0 && (
                  <aside className="panel" aria-label="安装提示" style={{ overflowWrap: 'anywhere' }}>
                    <p className="panel-title">安装提示</p>
                    <ul style={{ margin: 0, paddingInlineStart: 20 }}>
                      {warnings.map(({ label, detail, fix }, index) => (
                        <li key={`${index}:${label}`}>
                          <span>{serviceMessage(label, '有工具尚未就绪')}</span>
                          {detail && <p>{serviceMessage(detail, '请在下方重新检测安装状态')}</p>}
                          {fix && <p>{serviceMessage(fix, '')}</p>}
                        </li>
                      ))}
                    </ul>
                  </aside>
                )}
                {installError && <p role="alert">{installError}</p>}
                {paused && <aside className="panel" role="status" style={{ overflowWrap: 'anywhere' }}>
                  <p>{toolName(paused.id)} 的安装结果待核实，余下 {paused.remaining.length} 项已暂停。</p>
                  <details><summary>查看安装编号</summary>{paused.jobId}</details>
                  <button type="button" className="sm-btn" disabled={busyInstalling}
                    onClick={() => void runInstall([], paused)}>{busyInstalling ? '正在查回…' : '查回原安装任务'}</button>
                </aside>}
                {!paused && remaining.length > 0 && <aside className="panel" role="status">
                  <p>已查回原安装任务，余下工具为 {remaining.map(toolName).join('、')}。</p>
                  <button type="button" className="sm-btn" disabled={busyInstalling || envLoading}
                    onClick={() => void runInstall(remaining.filter(id => tools.some(t =>
                      t.id === id && t.state !== 'ok' && t.state !== 'no_dir')))}>继续安装未就绪的工具</button>
                </aside>}
                <EnvBoard
                  tools={tools}
                  python={python}
                  loading={envLoading}
                  error={envError}
                  jobs={jobs}
                  anyRunning={anyRunning}
                  onRefresh={() => { setEnvLoading(true); setEnvError(''); void refreshEnv(true) }}
                  onInstall={id => runInstall([id])}
                  onInstallMany={ids => runInstall(ids)}
                />
              </section>
            )}

            {sec === 'more' && (
              <section className="st-sec active">
                <div className="panel-top">
                  <span className={`pill ${proxyCfg?.proxy ? 'ok' : 'off'}`}><span className="dot" />
                    {proxyLoading ? '正在读取代理配置' : proxyCfg?.proxy ? '代理已配置' : proxyCfg ? '代理未配置' : '代理配置待读取'}</span>
                  <span className="desc">用于访问外部服务，微信和已单独设置的服务仍使用各自的连接方式。</span>
                  <span className="spacer" />
                </div>
                <div className="board">
                  <div style={{ padding: 14 }}>
                    <label htmlFor="settings-proxy" className="field-label">
                      网络代理地址
                    </label>
                    <input
                      id="settings-proxy" className="sm-field"
                      style={{ width: '100%', boxSizing: 'border-box' }}
                      value={proxyInput}
                      disabled={!proxyCfg || proxyLoading || proxyCfg.source === 'env' || proxyBusy}
                      onChange={(e) => { setProxyInput(e.target.value); setProxyErr(''); setProxyMsg('') }}
                      placeholder="http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"
                    />
                    {proxyCfg?.source === 'env' && (
                      <div className="foot-note" style={{ marginTop: 8 }}>
                        此地址由管理员设置，请联系管理员修改后重启。
                      </div>
                    )}
                    {proxyErr && <div className="env-error" style={{ marginTop: 8 }}>{proxyErr}</div>}
                    {proxyMsg && <div className="foot-note" style={{ marginTop: 8 }}>{proxyMsg}</div>}
                    <div className="sm-actions proxy-actions">
                      <button
                        className="btn btn-sm btn-primary"
                        disabled={!proxyCfg || proxyLoading || proxyBusy || proxyCheckBusy || proxyCfg.source === 'env'}
                        onClick={() => void saveProxy()}
                      >
                        {proxyBusy ? '保存中…' : '保存'}
                      </button>
                      {proxyCfg?.proxy && proxyCfg.source === 'envfile' && (
                        <button className="btn btn-sm btn-ghost" disabled={proxyBusy || proxyCheckBusy} onClick={clearProxy}>
                          清除代理
                        </button>
                      )}
                      {!proxyLoading && !proxyCfg && <button type="button" className="btn btn-sm"
                        disabled={proxyCheckBusy} onClick={() => {
                          setProxyLoading(true)
                          setProxyEndpoints(null)
                          setProxyErr('')
                          setProxyReload(value => value + 1)
                        }}>重新读取代理配置</button>}
                      <button className="btn btn-sm" type="button" disabled={proxyBusy || proxyCheckBusy || proxyLoading}
                        onClick={() => void checkProxy()}>
                        {proxyCheckBusy ? '正在检查…' : '检查本机代理'}
                      </button>
                    </div>
                    {proxyEndpoints && <div className="foot-note" role="status" aria-live="polite" style={{ marginTop: 8 }}>
                      {proxyEndpoints.length ? (
                        <ul>{proxyEndpoints.map(endpoint => <li key={endpoint.address}>
                          {endpoint.address} {endpoint.reachable ? '可连接' : '无法连接'}
                        </li>)}</ul>
                      ) : '当前没有可检查的本机代理地址。'}
                    </div>}
                    <div className="foot-note" style={{ marginTop: 10 }}>
                      此处只检查本机代理。请分别测试模型连接和平台登录。
                    </div>
                    <div className="foot-note" style={{ marginTop: 10 }}>
                      保存后，对新启动的登录和发布任务生效。
                      当前生效：{proxyCfg ? proxyCfg.proxy || '（未配置，回退系统代理）' : '（待确认）'}
                    </div>
                  </div>
                  {supportsProviders && !preview && <div className="settings-network-test">
                    <h3>服务连接检查</h3>
                    <p className="foot-note">测试会向已保存的对话和转写服务商发送请求，可能产生费用。</p>
                    {!!modelErr && <p role="alert">暂时无法读取服务配置。请先检查本机服务，再返回对话与写作重新读取。</p>}
                    <button type="button" className="sm-btn" onClick={() => void doSelftest('all')}
                      disabled={busy || testing || modelLoading || !!modelErr || !!dirtyChannels.length}>
                      {testing && selftest?.channel === 'all' ? '测试中…' : '测试对话与转写连接'}
                    </button>
                    {dirtyChannels.length > 0 && <p className="foot-note">请先保存或放弃服务连接的修改</p>}
                    {selftest?.channel === 'all' && selftestNote && <p role="status">{selftestNote}</p>}
                  </div>}
                  <div style={{ padding: 14, borderTop: '1px solid var(--border)' }}>
                    <h3>本机服务</h3>
                    <div className="foot-note" style={{ marginBottom: 10 }}>
                      配置未生效或连接异常时可以重启。请先保存修改，服务恢复后页面会自动刷新。
                    </div>
                    <button className="btn btn-sm" disabled={restartBusy} onClick={() => void restartService()}>
                      {restartBusy ? '重启中…' : '重启本机服务'}
                    </button>
                    {restartMsg && <div className="foot-note" style={{ marginTop: 8 }}>{restartMsg}</div>}
                  </div>
                </div>
              </section>
            )}
          </div>
          {sec === 'model' && !modelErr && !runtimeError && !modelLoading && !preview && (chan !== 'chat' || supportsProviders) && showServiceActions &&
            <footer className="settings-save">
              {actionNote && <p role={/失败|未收到|尚未确认/.test(actionNote) ? 'alert' : 'status'}>{actionNote}</p>}
              <div className="settings-save-actions">
                {showChatCheck && <button type="button" className="sm-btn sm-btn--ghost" disabled={busy || testing}
                  onClick={() => void checkChat()}>{checkingChat ? '读取中…' : '查回最新配置'}</button>}
                {dirty && <button type="button" className="sm-btn sm-btn--ghost" disabled={busy}
                  onClick={() => {
                    if (!window.confirm(`放弃「${heading}」的未保存修改？`)) return
                    const rows = savedRows[chan] || []
                    if (chan === 'chat') setChatRows(rows)
                    else if (chan === 'transcribe') setTransRows(rows)
                    else setMediaRows(previous => ({ ...previous, [chan]: rows }))
                    if (chan === 'speech') setNarratorVoiceId(savedNarratorVoice)
                    setSavedNote('')
                    setSelftestNote('')
                    setModelLists({})
                    setOpenDd({})
                  }}>放弃修改</button>}
                {hasSelftest && canSave && <button className={dirty ? 'sm-btn' : 'sm-btn sm-btn--primary'}
                  type="button" onClick={() => void doSelftest(chan)}
                  disabled={busy || testing || dirty || !canSave || missingFields}
                  title={dirty ? '请先保存当前修改' : '对已保存的服务发起连接测试'}>
                  {testing && selftest?.channel === chan ? '测试中…' : chan === 'chat' && localPrimary ? '测试在线服务' : '测试连接'}
                </button>}
                {dirty && <button className="sm-btn sm-btn--primary"
                  type="button" onClick={() => void saveCurrent()}

                  disabled={busy || testing || !canSave || missingFields || (showChatCheck && (!chatRevision || (!!chatComparison &&
                    chatComparison.revision !== chatRevision)))}>
                  {saving && savedChannel === chan ? '保存中…' : '保存配置'}
                </button>}
              </div>
            </footer>}
        </section>
      </div>
    </dialog>
  )
}
