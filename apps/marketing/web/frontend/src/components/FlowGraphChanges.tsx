import { stepNumber,type Graph,caption, titleOf, type Plugins } from '../lib/skillsFlow'
import { changeLabels,type GraphDelta } from '../lib/flowGraphDiff'

export default function FlowGraphChanges({ graph,delta,plugins,label,locate }:{
  graph:Graph
  delta:GraphDelta
  plugins:Plugins
  label:string
  locate?:(id:string)=>void
}){
  if(!delta.rows.length&&!delta.settings.length)return null
  const summary=delta.semantic ? (delta.affected.length?'需重验 '+delta.affected.length+' 步':'执行条件有变化')
    :delta.positionsOnly?'仅布局':'仅显示变化'
  return <details className="sf-impact">
    <summary>{label} · {summary}</summary>
    {delta.settings.length>0&&<p>流程设置 · {delta.settings.join('、')}</p>}
    {delta.rows.map(({ node,type,reasons,fields,upstream })=><div key={node.id} className="sf-item">
      <div className="sf-row">
        <span className="sf-status" data-state={type==='layout'?'draft':'waiting'}>{changeLabels[type]}</span>
        <span className="sf-spacer">{type!=='removed'&&stepNumber(graph,node.id)+' · '}{titleOf(node,plugins)}</span>
        {locate&&type!=='removed'&&<button type="button" className="sm-btn sm-btn--ghost"
          aria-label={'定位变更 '+stepNumber(graph,node.id)} onClick={()=>locate(node.id)}>定位</button>}
      </div>
      <p>{upstream?'依赖'+stepNumber(graph,upstream):[...reasons,...fields.map(caption)].join('、')}</p>
    </div>)}
    <p>{delta.semantic?'改用新方法时，请重新核对受影响结果。原任务仍按原版本继续，正式运行会从头执行。':'执行逻辑不变，无需重新启用或重跑。'}</p>
  </details>
}
