import { flowProfiles, useEditorialDirectory } from '../lib/editorialProfile'
import {
  IconAlgorithmUpdates, IconArchive, IconCheck, IconChevron, IconCompass, IconEdit, IconFile,
  IconIdea, IconLayers, IconLayout, IconNewsIntel, IconPlus, IconProfile, IconRetry, IconRssFeed,
  IconSkills, IconText, IconTrendingTopics,
} from './icons'
import { basic, editorial, type Plugins } from '../lib/skillsFlow'

const icons:Record<string,typeof IconLayers> = {
  trigger:IconCompass, skill:IconSkills, condition:IconAlgorithmUpdates, loop:IconRetry, merge:IconLayers,
  subflow:IconLayout, human:IconProfile, dataset:IconArchive, 'copy.text':IconText, 'manuscript.draft':IconFile,
  'editorial.collect':IconRssFeed, 'editorial.pitch':IconIdea, 'editorial.write':IconEdit, 'editorial.review':IconCheck,
  'editorial.deliver':IconNewsIntel, 'rsi.propose':IconTrendingTopics,
}
export function NodeIcon({kind}: {kind:string}) {
  const Icon = icons[kind] || IconLayers
  return <span aria-hidden="true" className="sf-symbol" data-kind={kind}><Icon size={17}/></span>
}

const recipes = [
  {label:'基础简报', adapter:'brief', description:'核对公开来源并送审，无需模型', icon:'editorial.collect'},
  {label:'长稿采编', adapter:'article', description:'选择采编插件和模型，授权后写稿与审校', icon:'skill'},
  {label:'文案送审', description:'整理正文，人工确认后写入稿库', icon:'manuscript.draft'},
]
export function GettingStarted({account,plugins,busy,start}: {account:string;plugins:Plugins;busy:boolean;start:(label:string)=>void}) {
  const { directory, error, refresh } = useEditorialDirectory(account)
  function available(adapter?: string) {
    return !adapter || !!directory && flowProfiles(directory, adapter).some(profile => !profile.unavailable)
  }
  return <div className="sf-welcome">
    <div className="sf-row">
      <h2>创建工作流</h2>
      <button className="btn btn-sm" disabled={busy || !plugins.trigger} onClick={() => start('')}><IconPlus size={15}/>从空白开始</button>
    </div>
    <p>添加第一个节点，或从以下模板开始编辑。</p>
    {error && <p role="alert">{error} <button className="btn btn-sm" onClick={refresh}>重试</button></p>}
    {!account && <a href="#/accounts">选择经营账号以使用采编模板</a>}
    <div className="sf-recipes">
      {recipes.map(recipe => <button key={recipe.label} aria-label={recipe.label}
        disabled={busy || !available(recipe.adapter) || !(recipe.label === '文案送审' ? basic : editorial).every(k => plugins[k])}
        onClick={() => start(recipe.label)}>
        <NodeIcon kind={recipe.icon}/>
        <span>{recipe.label}<small>{available(recipe.adapter) ? recipe.description : !account ? '请先选择公众号' : directory ? directory.platform === 'wechat-oa' ? '此账号缺少可用的采编插件' : '请切换到公众号' : '等待核对账号与插件'}</small></span>
        <IconChevron size={16}/>
      </button>)}
    </div>
  </div>
}
