import type { Readiness } from './AnalyticsReadiness'

const guidance:Record<string,string>={
  '账号尚未绑定，可继续内部经营':'请在经营账号的「连接与授权」中核对平台身份，或先手动登记作品反馈。',
  '此账号绑定尚无本地统计快照':'还没有演练数据，可先手动登记作品反馈。',
  '本地统计快照格式无效':'演练数据不完整，请核对来源文件。',
  '统计快照与绑定身份不一致':'这份数据属于其他身份，请核对当前账号。',
  '快照没有可用指标':'尚未提供粉丝、获赞或作品数。',
  '快照观察时间不得晚于当前时间':'数据时间晚于当前时间，请检查采集日期。',
  '该绑定尚无已配置的平台采集入口':'此账号暂时无法读取平台统计，可手动登记作品反馈。',
  '绑定代次已变更，原操作已拒绝':'账号授权已变更，请刷新后重新检查。',
}

export function readinessHint(result:Readiness){
  if(result.status==='ready')return result.mode==='simulation'?'演练数据已就绪，仅在本机读取。':'读取时将核对平台登录和账号身份。'
  return guidance[result.reason]??result.reason
}
