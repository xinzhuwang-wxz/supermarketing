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
  {label:'文案送审', description:'填写标题或正文，先试跑人工审核', icon:'manuscript.draft'},
  {label:'基础简报', adapter:'brief', description:'核对公开来源并送审，无需模型', icon:'editorial.collect'},
  {label:'长稿采编', adapter:'article', description:'选择采编插件和模型，授权后写稿与审校', icon:'skill'},
]
export function GettingStarted({account,plugins,busy,start}: {account:string;plugins:Plugins;busy:boolean;start:(label:string)=>void}) {
  const { directory, error, refresh } = useEditorialDirectory(account)
  function available(adapter?: string) {
    return !adapter || !!directory && flowProfiles(directory, adapter).some(profile => !profile.unavailable)
  }
  const unavailable = !account ? '请先选择公众号' : error ? '采编模板暂时不可用'
    : !directory ? '等待核对账号与插件' : directory.platform === 'wechat-oa' ? '此账号缺少可用的采编插件' : '请切换到公众号'
  return <div className="sf-welcome">
    <div className="sf-row">
      <h2>创建工作流</h2>
      <button className="btn btn-sm" disabled={busy || !plugins.trigger} onClick={() => start('')}><IconPlus size={15}/>从空白开始</button>
    </div>
    <p>选个模板，核对每一步后保存草稿。试运行不会发布。</p>
    <div className="sf-recipes">
      {recipes.map(recipe => <button key={recipe.label} aria-label={recipe.label}
        disabled={busy || !available(recipe.adapter) || !(recipe.label === '文案送审' ? basic : editorial).every(k => plugins[k])}
        onClick={() => start(recipe.label)}>
        <NodeIcon kind={recipe.icon}/>
        <span>{recipe.label}<small>{available(recipe.adapter) ? recipe.description : unavailable}</small></span>
        <IconChevron size={16}/>
      </button>)}
    </div>
    {!account && <a href="#/accounts">选择经营账号以使用采编模板</a>}
    {error && <p role="alert">{error} <button className="sm-btn" onClick={refresh}>重新读取采编模板</button></p>}
  </div>
}
