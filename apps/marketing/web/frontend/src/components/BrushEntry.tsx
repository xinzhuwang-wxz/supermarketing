// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { displayName } from '../lib/skillDisplayNames'
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { IconSkills, IconPlus } from './icons'
import { fetchSkills } from '../lib/api';
import { capabilityMenu } from '../lib/capabilityMenu';
import type { CapabilityItem } from '../lib/capabilityMenu'
import { skillDescription } from '../lib/skillPresentation'

const taskLabel = (item: CapabilityItem) => item.label.replace('内容日历底座', '内容日历').replace('小红书图文总入口', '小红书图文');

const taskDescription = (item: CapabilityItem) => {
  const description = skillDescription(item.desc, item.skill || undefined)
  return description === '填写你的需求，即可开始。' || /\b(?:API|SDK|CLI|JSON|HTML|CSS|SKILL|URL|provider|prompt|playwright)\b|[a-z]+-[a-z]+|脚本文件|管线|产线|底座|路由|调用|渲染|供应商|自动触发/i.test(description)
    ? `处理${taskLabel(item)}相关的工作` : description
}

export function TaskName({ skill }: { skill: string }) {
  const name = displayName(skill)
  return name === skill ? '所选技能' : name
}

export default function BrushEntry({ onPick }: { onPick: (text: string, skill?: string) => void }) {
  const [open, setOpen] = useState(false)
  const [tab, setTab] = useState('');
  const [groups, setGroups] = useState<ReturnType<typeof capabilityMenu>>([]);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [retry, refresh] = useState(0);
  useEffect(() => {
    if (!open) return;
    let current = true;
    setLoading(true);
    setFailed(false);
    fetchSkills().then(items => {
      if (current) setGroups(capabilityMenu(items));
    }).catch(() => { if (current) setFailed(true); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [open, retry]);
  const [q, setQ] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const search = useRef<HTMLInputElement>(null)
  useLayoutEffect(() => {
    if (!open) return
    dialog.current?.showModal()
    if (window.matchMedia('(pointer: fine)').matches) search.current?.focus()
  }, [open])
  const query = q.trim().toLowerCase()
  const hit = (it: CapabilityItem) => !query || `${taskLabel(it)} ${it.label} ${it.desc || ''} ${it.skill || ''}`.toLowerCase().includes(query)
  const active = groups.find(group => group.id === tab) ?? groups[0];
  const visible = loading || failed ? [] : (query || !active ? groups : [active])
    .map(group => ({ ...group, items: group.items.filter(hit) }))
    .filter(group => group.items.length);

  const pick = (it: CapabilityItem, group?: string) => {
    const label = taskLabel(it)
    const request = group === 'publish' && !['跨平台一键', '多平台改编', '短链 / UTM'].includes(it.label)
        ? `帮我准备发布到${label}的内容，我会接着提供素材和要求。`
        : `帮我完成${label}，我会接着提供素材和要求。`
    dialog.current?.close()
    onPick(request, it.skill)
  }

  return (
    <div className="brush-entry">
      <button type="button" className="sm-btn sm-btn--ghost chat-capabilities" aria-label="看看能做什么" title="看看能做什么" aria-haspopup="dialog"
        onClick={() => { setGroups([]); setLoading(true); setOpen(true); }}>
        <IconSkills size={17} />任务
      </button>
      {open && <dialog ref={dialog} className="chat-task-dialog" aria-label="选择任务" onClose={() => { setOpen(false); setQ('') }}
        onClick={(event) => { if (event.target === event.currentTarget) event.currentTarget.close() }}>
        <div className="chat-task-content">
          <div className="brush-panel-head">
            <div className="brush-panel-headline">
              <h2 className="sm-section-title">选择任务</h2>
              <p className="brush-panel-sub">选中后加入草稿，编辑好再发送</p>
            </div>
            <button type="button" className="brush-close" onClick={() => dialog.current?.close()} aria-label="关闭">×</button>
          </div>
          <div className="chat-task-search">
            <input ref={search} className="sm-field" type="search" placeholder="搜索全部任务" aria-label="搜索全部任务"
              value={q} onChange={event => setQ(event.target.value)} />
          </div>
          {!query && <div className="brush-tabs">
            {groups.map(t => (
              <button type="button" key={t.id} className="sm-btn sm-btn--ghost"
                aria-pressed={t.id === active?.id} onClick={() => setTab(t.id)}>{t.label}</button>
            ))}
          </div>}
          <div className="brush-body" key={query || tab}>
            {loading && <p role="status">正在读取已安装的技能…</p>}
            {failed && <p role="alert">无法读取技能 <button className="sm-btn" onClick={() => refresh(n => n + 1)}>重试</button></p>}
            {!loading && !failed && !groups.length && <p role="status">尚未安装技能，可直接在对话框描述任务。</p>}
            {visible.map(g => (
              <div key={g.id || g.label} className="brush-grp">
                <div className="brush-grp-name">{g.label} · {g.items.length}</div>
                {g.items.map(it => (
                  <button type="button" key={it.skill || it.label} className="brush-item" onClick={() => pick(it, g.id)}>
                    <span className="brush-il">{taskLabel(it)}</span>
                    {it.needsSetup && <span className="brush-chip-pipe">需配置</span>}
                    <span className="brush-idesc">{taskDescription(it)}</span>
                    <IconPlus size={16} />
                  </button>
                ))}
              </div>
            ))}
            {!loading && !failed && !!groups.length && !visible.length && <p role="status">没有找到匹配的任务，试试其他关键词</p>}
          </div>
        </div>
      </dialog>}
    </div>
  )
}
