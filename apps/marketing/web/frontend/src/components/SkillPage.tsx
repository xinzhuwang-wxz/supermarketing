// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { mergeTasks, splitTask } from '../lib/skillMaterials'
import type { GenerationSelection } from '../lib/api'
import './SkillCatalog.css'
import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import type { ComponentType } from 'react'
import { fetchSkills } from '../lib/api'
import type { SkillItem } from '../lib/api'
import type { Page } from './Sidebar'
import type { SettingsTarget } from './SettingsPanel'
import SkillDrawer from './SkillDrawer'
import contracts from '../lib/skillContracts.json'
import { saveSkillInput, skillInput } from '../lib/store'
import { displayName } from '../lib/skillDisplayNames'
import { skillPreparation } from '../lib/skillPreparation'
import { skillDescription } from '../lib/skillPresentation'
import { planningSkillIcons } from './skillIconsPlanning'
import { produceSkillIcons } from './skillIconsProduce'
import { publishSkillIcons } from '../lib/skillIconsPublish'
import { brandSkillIcons } from './skillIconsBrand'
import {
  IconBookmark, IconChevron, IconSearch, IconCompass, IconSkills, IconSend, IconChart, IconLayers,
  IconVideo, IconImage, IconMusic, IconMic, IconText, IconLayout, IconProfile, IconOutputs,
  IconAlgorithmUpdates, IconCompetitorAnalysis, IconContentGap, IconPlatformDiff, IconEventCalendar,
  IconNewsIntel, IconRssFeed, IconTrendingTopics, IconAudienceUgc,
} from './icons'

interface SkillPageProps {
  scope: string
  persona: string
  apiDirect: boolean
  settingsOpen: boolean
  onSettings: (target: SettingsTarget) => void
  onRun?: (skillName: string, input: string, generation?: GenerationSelection, count?: number) => void
  onPrepare: (skillName: string, input: string, generation?: GenerationSelection, count?: number) => void
  onNavigate: (page: Page) => void
}

type IconC = ComponentType<{ size?: number }>
type LayerMeta = { key: string; label: string; Icon: IconC }

const LAYERS: LayerMeta[] = [
  { key: 'discover', label: '发现', Icon: IconSearch },
  { key: 'plan', label: '策划', Icon: IconCompass },
  { key: 'produce', label: '制作', Icon: IconSkills },
  { key: 'publish', label: '发布', Icon: IconSend },
  { key: 'attribute', label: '归因', Icon: IconChart },
  { key: 'general', label: '通用', Icon: IconLayers },
]
const LAYER_META: Record<string, LayerMeta> = Object.fromEntries(LAYERS.map(l => [l.key, l]))
const OTHER: LayerMeta = { key: 'other', label: '其他', Icon: IconLayers }

const specific: Record<string, IconC> = {
  'skill-algorithm-updates': IconAlgorithmUpdates,
  'skill-competitor-analysis': IconCompetitorAnalysis,
  'skill-content-gap-analysis': IconContentGap,
  'skill-cross-platform-diff': IconPlatformDiff,
  'skill-event-calendar': IconEventCalendar,
  'skill-news-intelligence': IconNewsIntel,
  'skill-rss-aggregator': IconRssFeed,
  'skill-trending-topics': IconTrendingTopics,
  'skill-ugc-discovery': IconAudienceUgc,
  ...planningSkillIcons,
  ...produceSkillIcons,
  ...publishSkillIcons,
  ...brandSkillIcons,
}

// 按 skill 名关键词映射线性图标（无匹配退回层图标）
function iconFor(name: string, LayerIcon: IconC): IconC {
  const n = name.toLowerCase()
  if (Object.hasOwn(specific, n)) return specific[n]
  const map: [RegExp, IconC][] = [
    [/video|clip|reframe|highlight|beat|slideshow|intro|chapter/, IconVideo],
    [/image|img|photo|poster|infographic|comparison|meme|remove-bg|green-screen|enhance/, IconImage],
    [/music|audio|bgm|mix|denoise/, IconMusic],
    [/voice|tts|clone|subtitle/, IconMic],
    [/card|xhs|xiaohongshu|note/, IconLayout],
    [/copy|writ|text|polish|condens|style|format|content/, IconText],
    [/chart|data|report|roi|analy|insight|scor/, IconChart],
    [/publish|upload|wechat|zhihu|bilibili|douyin|kuaishou|channel/, IconSend],
    [/rss|trend|news|discover|ugc|competitor|hot/, IconSearch],
    [/profile|persona|brand|position|audience/, IconProfile],
    [/schedul|calendar|plan|strategy|campaign|matrix/, IconCompass],
    [/asset|template|batch|doc|mindmap|link/, IconOutputs],
  ]
  for (const [re, C] of map) if (re.test(n)) return C
  return LayerIcon
}

const LAYER_DESC: Record<string, string> = {
  discover: '找素材与选题', plan: '规划内容与活动', produce: '写稿、制图与剪辑',
  publish: '检查与交付', attribute: '复盘作品表现', general: '整理日常工作', other: '更多工具',
}

const WORKFLOWS = [
  ['dashboard', '经营矩阵与效果反馈'], ['accounts', '经营账号与渠道授权'], ['profile', '画像与逐号账号包'],
  ['flows', '工作流与运行记录'], ['outputs', '素材权利、拍摄与媒体任务'], ['trends', '热点雷达'], ['leadRadar', '潜在客户雷达'],
  ['ideas', '选题、分配与作品审稿'], ['calendar', '内容日历与已审排期'], ['publish', '发布与原操作核查'],
] as const

export default function SkillPage({ scope: owner, persona, apiDirect, onRun, onPrepare, onNavigate, settingsOpen,
  onSettings }: SkillPageProps) {
  const [skills, setSkills] = useState<SkillItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [category, setCategory] = useState('')
  const [scope, setScope] = useState('all')
  const [query, setQuery] = useState('')
  const bookmarkKey=JSON.stringify(['sm-bookmarks',owner,persona])
  const [bookmarks,setBookmarks]=useState<{ key:string;items:string[] }>()
  const favorites=useMemo(()=>{
    if(bookmarks?.key===bookmarkKey)return bookmarks.items
    try{
      const stored=JSON.parse(localStorage.getItem(bookmarkKey)||'[]')
      return Array.isArray(stored)?stored.filter((name):name is string=>typeof name==='string'):[]
    }catch{return []}
  },[bookmarks,bookmarkKey])
  function favorite(name:string){
    const items=favorites.includes(name)?favorites.filter(key=>key!==name):[name,...favorites]
    setBookmarks({ key:bookmarkKey,items })
    try{localStorage.setItem(bookmarkKey,JSON.stringify(items))}catch{ /* Keep in this view. */ }
  }
  const page=useRef<HTMLDivElement>(null)
  const [selected, setSelected] = useState<string | null>(null)

  const trigger = useRef<HTMLElement | null>(null)
  const search = useRef<HTMLInputElement>(null)
  const selectSkill = (name: string, source: HTMLElement) => {
    trigger.current = source
    setSelected(name)
  }
  const closeSkill = () => {
    setSelected(null)
    if (selected) {
      const saved = skillInput(persona, selected, owner)
      setDraftUpdate({ owner, persona, name: selected, exists: !!saved.input || saved.existingFootageOnly })
    }
    requestAnimationFrame(() => {
      const source = trigger.current
      if (source?.isConnected) source.focus({ preventScroll: true })
      else search.current?.focus()
    })
  }
  const draftKey = JSON.stringify([owner, persona, selected])
  const loadId = useRef(0)
  const load = useCallback(() => {
    const id = ++loadId.current
    return fetchSkills()
      .then((next) => { if (id === loadId.current) { setSkills(next); setError('') } })
      .catch(() => { if (id === loadId.current) setError('加载技能列表失败') })
      .finally(() => { if (id === loadId.current) setLoading(false) })
  }, [])
  const reload = () => {
    setLoading(true)
    setError('')
    return load()
  }
  useEffect(() => {
    const loadEpoch = loadId
    if (!settingsOpen) void load()
    return () => { loadEpoch.current++ }
  }, [load, settingsOpen])

  const [draftUpdate, setDraftUpdate] = useState<{ owner: string; persona: string; name: string; exists: boolean }>()
  const draftNames = useMemo(() => {
    return new Set(skills.filter((skill) => {
      if (draftUpdate?.owner === owner && draftUpdate.persona === persona && draftUpdate.name === skill.name) return draftUpdate.exists
      const draft = skillInput(persona, skill.name, owner)
      return draft.input || draft.existingFootageOnly
    }).map(skill => skill.name))
  }, [owner, persona, skills, draftUpdate])

  const filtered = useMemo(() => {
    const words = query.toLowerCase().trim().split(/\s+/).filter(Boolean)
    return skills.filter((s) => {
      if (scope === 'favorites' && !favorites.includes(s.name)) return false
      if (scope === 'ready' && s.needsApi && !s.apiConfigured) return false
      if (scope === 'draft' && !draftNames.has(s.name)) return false
      if (scope === 'config' && (!s.needsApi || s.apiConfigured)) return false
      const terms = [Object.hasOwn(contracts, s.name) ? contracts[s.name as keyof typeof contracts] : '', s.name, s.description, displayName(s.name), skillDescription(s.description, s.name),
        skillPreparation(s.name)?.available,LAYER_META[s.layer]?.label].join(' ').toLowerCase()
      return words.every(word=>terms.includes(word))
    })
  }, [skills, query, scope, draftNames, favorites])
  useEffect(()=>{ page.current?.scrollTo({ top:0 }) },[query,category,scope])

  const grouped = useMemo(() => {
    const g: Record<string, SkillItem[]> = {}
    for (const s of filtered) {
      const key = Object.hasOwn(LAYER_META, s.layer) ? s.layer : 'other';
      (g[key] ||= []).push(s)
    }
    return g
  }, [filtered])

  const categories = [...LAYERS, OTHER].filter(l => grouped[l.key]?.length || category === l.key)
  const orderedLayers = categories.filter(l => grouped[l.key]?.length && (!category || l.key === category))
  const reset = () => { setQuery(''); setScope('all'); setCategory('') }
  const favoriteCount=skills.filter(s=>favorites.includes(s.name)).length
  const visible=orderedLayers.reduce((total,layer)=>total+grouped[layer.key].length,0)
  const needApiCount = skills.filter(s => s.needsApi && !s.apiConfigured).length

  return (
    <div className="skills-page" ref={page}>
      <header className="skills-page-head">
        <div className="skill-heading">
          <h1 className="page-title sm-mobile-title">技能中心</h1>
          <span>{persona ? '画像 · ' + persona : '通用模式'} · {skills.length} 项技能</span>
        </div>
        <details className="skill-links">
          <summary>相关页面</summary>
          <nav aria-label="运营相关页面" className="skill-workflows">
            {WORKFLOWS.map(([page, label]) => <button className="sm-btn sm-btn--ghost" key={page} type="button"
              onClick={() => onNavigate(page)}>{label}</button>)}
          </nav>
        </details>
      </header>
      <div className="skill-filters">
        <label className="skill-search">
          <span className="skill-search-ic"><IconSearch size={16} /></span>
          <input ref={search} type="search" className="sm-field" aria-label="搜索工作规则或用途"
            placeholder="搜索用途，如选题、字幕、交接" value={query} onChange={(e)=>{setQuery(e.target.value);setCategory('')}}
            onKeyDown={(e)=>{
              if(e.key==='Enter'&&!e.nativeEvent.isComposing&&visible===1){
                const result=page.current?.querySelector<HTMLElement>('.skill-card')
                if(result)selectSkill(grouped[orderedLayers[0].key][0].name,result)
              }
              if(e.key==='Escape'){e.preventDefault();setQuery('')}
            }} />
        </label>
        <select className="sm-field" aria-label="按技能状态筛选" value={scope}
          onChange={(e) => { setScope(e.target.value); setCategory('') }}>
          <option value="all">全部状态</option>
          <option value="favorites">收藏 · {favoriteCount}</option>
          <option value="ready">无需补配置 · {skills.length-needApiCount}</option>
          <option value="draft">有草稿 · {draftNames.size}</option>
          <option value="config">待配置 · {needApiCount}</option>
        </select>
        <select className="sm-field skill-mobile-filter" aria-label="按技能分类筛选" value={category}
          onChange={e => setCategory(e.target.value)}>
          <option value="">全部分类</option>
          {categories.map(layer => <option value={layer.key} key={layer.key}>{layer.label} · {grouped[layer.key]?.length || 0}</option>)}
        </select>
      </div>

      {error && <div className="notice-error" role="alert">
        {error} <button className="btn btn-sm" onClick={reload}>重试</button>
      </div>}

      <div className="skills-body">
        <nav className="skill-categories" aria-label="按技能分类筛选">
          <button type="button" className="skill-category" aria-pressed={!category && scope==='all'}
            onClick={() => { setCategory(''); setScope('all') }}>
            <IconLayers size={17} />全部分类<small>{filtered.length}</small>
          </button>
          {draftNames.size > 0 && <button type="button" className="skill-category" aria-pressed={scope==='draft'}
            onClick={() => { setScope(scope==='draft'?'all':'draft'); setCategory('') }}>
            <IconText size={17}/>继续填写<small>{draftNames.size}</small>
          </button>}
          <button type="button" className="skill-category skill-bookmarks" aria-pressed={scope==='favorites'}
            onClick={()=>{setScope(scope==='favorites'?'all':'favorites');setCategory('')}}>
            <IconBookmark size={17}/>我的收藏<small>{favoriteCount}</small>
          </button>
          {categories.map(layer => <button type="button" className="skill-category" key={layer.key}
            aria-pressed={category === layer.key} onClick={() => setCategory(layer.key)}>
            <layer.Icon size={17} />{layer.label}<small>{grouped[layer.key]?.length || 0}</small>
          </button>)}
        </nav>
        <div className="skill-results">
          {!loading&&!error&&(query||scope!=='all'||category)&&<div className="skill-filter-result">
            <span role="status">{visible} 项匹配{visible===1&&query?' · 回车打开':''}</span>
            {!!visible&&<button className="sm-btn sm-btn--ghost" type="button" onClick={reset}>清除筛选</button>}
          </div>}
          {loading && <div className="loading" role="status"><span className="spinner" />正在加载技能…</div>}
          {orderedLayers.length === 0 && !loading && !error && (
            <div className="empty-state" style={{ height: 240 }}>
              <div className="empty-icon"><IconSearch size={40} /></div>
              <p>{scope==='favorites'&&!favoriteCount?'点击技能右侧的书签，将常用技能加入收藏。':skills.length ? '没有符合筛选条件的技能' : '暂无可用技能'}</p>
              {!!skills.length && <button className="sm-btn" onClick={reset}>清除筛选</button>}
            </div>
          )}

          {orderedLayers.map(layer => (
            <section key={layer.key}>
              <h2 className="sm-section-title">{layer.label} <small>{grouped[layer.key].length}</small>
                <span>{LAYER_DESC[layer.key]}</span></h2>
              <div className="skill-grid">
                {grouped[layer.key].map((s) => {
                  const meta = Object.hasOwn(LAYER_META, s.layer) ? LAYER_META[s.layer] : OTHER
                  const Icon = iconFor(s.name, meta.Icon)
                  return (
                    <div key={s.name} className="skill-choice">
                      <div
                        className="skill-card"
                        role="button"
                        aria-haspopup="dialog"
                        tabIndex={0}
                        onClick={event => selectSkill(s.name, event.currentTarget)}
                        onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); selectSkill(s.name, event.currentTarget) } }}
                      >
                        <div className="skill-card-icon" aria-hidden="true"><Icon size={20} /></div>
                        <div className="skill-card-content">
                          <div className="skill-card-head">
                            <div className="skill-card-name">{displayName(s.name)}</div>
                            {draftNames.has(s.name) && <span className="skill-draft-label">有草稿</span>}
                            {s.needsApi && (s.apiConfigured
                              ? <span className="badge badge-ok">已配置</span>
                              : <span className="badge badge-warn" title="需要先配置服务">待配置</span>)}
                          </div>
                          <div className="skill-card-desc">{skillDescription(s.description, s.name)}</div>
                          {s.needsApi && !s.apiConfigured && skillPreparation(s.name) &&
                            <small className="skill-draft-label">{skillPreparation(s.name)?.available}</small>}
                        </div>
                        <IconChevron size={16} />
                      </div>
                      <button type="button" aria-pressed={favorites.includes(s.name)}
                        aria-label={(favorites.includes(s.name)?'取消收藏':'收藏')+displayName(s.name)}
                        title={favorites.includes(s.name)?'取消收藏':'加入收藏'}
                        className="sm-btn sm-btn--ghost skill-favorite" onClick={()=>favorite(s.name)}><IconBookmark size={16}/></button>
                    </div>
                  )
                })}
              </div>
            </section>
          ))}
        </div>
      </div>

      {selected && (
        <SkillDrawer
          key={draftKey}
          scope={owner}
          draft={skillInput(persona, selected, owner)}
          settingsOpen={settingsOpen}
          onSettings={onSettings}
          catalog={skills}
          onTransfer={(target, material, count) => {
            const old = skillInput(persona, target, owner)
            const next = mergeTasks(splitTask(old.input, old.count), splitTask(material, count))
            saveSkillInput(persona, target, next.input, old.existingFootageOnly, owner, next.count)
            if (skillInput(persona, target, owner).input !== next.input) return false
            const original = skillInput(persona, selected, owner)
            setDraftUpdate({ owner, persona, name: selected, exists: !!original.input || original.existingFootageOnly })
            setSelected(target)
            return true
          }}
          skillName={selected}
          persona={persona}
          apiDirect={apiDirect}
          onClose={closeSkill}
          onConfigured={reload}
          onRun={onRun}
          onPrepare={onPrepare}
        />
      )}
    </div>
  )
}
