import { useEffect, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, request, type GenerationSelection } from '../lib/api'
import { chatScope } from '../lib/store'
import type { GenerationContract } from '../lib/generationContract'
import { writingScope } from '../lib/generationScope'
import RequirementsCheck from './RequirementsCheck'

type Preview = { generationContract: GenerationContract; accountName: string }
export function generationIntent(text: string) {
  if (/^(?:如何|怎样|怎么|介绍|解释|请解释|请介绍|什么是|为什么|能否解释|不要|别|无需|不需要)/.test(text.trim())) return null
  const skill = text.trim().match(/^(?:请执行\s+)?\/([a-zA-Z0-9][a-zA-Z0-9_-]*)(?=[\s，,:：。]|$)/)?.[1]
  if (skill) return skill
  const named = [...text.matchAll(/^[^\n]{0,24}使用[^\n]{0,16}读取[^\n]{0,12}skills\/builtin\/([a-z0-9-]+)\/SKILL\.md/gm)]
  if (named.length && new Set(named.map(item => item[1])).size === 1 && !/(?:不要|禁止|无需|不必|不)\s*(?:使用|读取)/.test(text)) return named[0][1]
  if (writingScope(text)) return ''
  return /(?:生成|创作|撰写|改写|制作|起草|润色|拟写|写|出稿|改稿|做一|排版|设计|整理|帮我做|画一).{0,60}(?:稿|文|帖|选题|卡片|海报|脚本|视频|图片|标题|封面|计划|矩阵|方案|简报|大纲|清单|推送|笔记|报告|口播|公众号|小红书|短剧|配图)/.test(text) ? '' : null
}

export function useAccountEpoch() {
  const [epoch, setEpoch] = useState(0)
  useEffect(() => {
    const changed = () => setEpoch(value => value + 1)
    const stopSelection = onAccountSelectionChange(changed)
    const stopBinding = onAccountBindingChange(changed)
    window.addEventListener('pageshow', changed)
    return () => { stopSelection(); stopBinding(); window.removeEventListener('pageshow', changed) }
  }, [])
  return [epoch, () => setEpoch(value => value + 1)] as const
}

// Preview reads configuration only. Unsent text and attachment bytes stay in the composer.
export function useChatRequirements(skill: string | null, initial?: GenerationSelection, refresh?: unknown, scope?: string, text = '') {
  const [epoch, reload] = useAccountEpoch()
  const [pinned, pin] = useState(initial)
  const [manualRefresh, setManualRefresh] = useState<string>()
  const [state, setState] = useState<{ key: string; data?: Preview; error?: string }>()
  const key = JSON.stringify([scope, skill, epoch])
  const [preview, setPreview] = useState({ key, refresh })
  if (preview.key !== key || !Object.is(preview.refresh, refresh)) {
    setPreview({ key, refresh })
    setState(undefined)
    if (skill === null) pin(undefined)
  }
  useEffect(() => {
    if (skill === null) return
    const controller = new AbortController()
    request<Preview>('/api/chat/requirements?skill=' + encodeURIComponent(skill), { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return
        const snapshot = data.generationContract
        if (scope && scope !== chatScope(snapshot.accountId || '', snapshot.bindingGeneration ?? undefined)) {
          throw new Error('当前账号与会话不一致，已保留输入。请切回原账号或刷新页面。')
        }
        setState({ key, data })
        pin(old => old?.skill === skill ? old : { skill, expectedDigest: data.generationContract.digest })
      }).catch((error) => {
        if (!controller.signal.aborted) setState({ key, error: error instanceof Error && !(error instanceof TypeError)
          ? error.message : '暂时无法读取交稿要求，请检查连接后重试' })
      })
    return () => controller.abort()
  }, [skill, key, refresh, scope])
  const data = state?.key === key ? state.data : undefined
  const error = state?.key === key ? state.error : ''
  const digest = data?.generationContract.digest
  const changed = !!digest && pinned?.expectedDigest !== digest
  const selection = skill !== null && pinned?.skill === skill ? pinned : undefined
  const task = writingScope(text, data?.generationContract)
  const panel = skill === null ? null : <div className="chat-requirements-preview">
    {data && <>
      <div className="req-account-row">
        <small>{data.accountName ? '经营账号 · ' + data.accountName : '本地工作区'}</small>
        {manualRefresh === key && <small role="status">已刷新</small>}
        <button type="button" className="sm-btn sm-btn--ghost" onClick={() => {
          setManualRefresh(JSON.stringify([scope, skill, epoch + 1]))
          reload()
        }}>刷新要求</button>
      </div>
      {task && <p role={task.blocked ? 'alert' : 'status'}>{task.message}</p>}
      <RequirementsCheck generationContract={data.generationContract} label={task?.summary ? '整稿要求（本次仅供参考）' : '本次要求'} preview defaultOpen={false} />
      {changed && <p role="alert">账号或要求已变化，原输入已保留。
        <button className="sm-btn" type="button" onClick={() => pin({ skill, expectedDigest: digest })}>采用当前要求</button>
      </p>}
    </>}
    {!data && <p role="status">{error || '正在读取本次要求…'}
      {error && <button type="button" className="sm-btn" onClick={reload}>重新读取</button>}
    </p>}
  </div>
  return { panel, selection, pending: skill !== null && (!data || !selection || changed || !!task?.blocked) }
}
