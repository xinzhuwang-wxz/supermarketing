import type { Fields } from './skillsFlow'

const reserved = /passwd|password|cookie|secret|token|authorization|api[-_]?key|credential|private[-_]?key|access[-_]?key|密码|密钥|令牌/i

function checkValue(value:unknown,path:string,depth:number) {
  if (depth > 24) throw Error(path+' 嵌套过深')
  if (typeof value === 'number' && (!Number.isFinite(value) || Math.abs(value)>Number.MAX_SAFE_INTEGER))
    throw Error(path+' 超出安全数字范围')
  if (typeof value === 'string' && (value.includes('\0') || /\bBearer\s+\S+|\bsk-[a-z0-9_-]{16,}|:\/\/[^/\s]+:[^/\s]+@|(?:token|secret|password|api[_-]?key)\s*[:=]\s*\S+|-----BEGIN [\w ]*PRIVATE KEY/i.test(value)))
    throw Error(path+' 请移除敏感值或无效字符')
  if (!value || typeof value !== 'object') return
  for (const [key,item] of Object.entries(value)) {
    const next = path + (Array.isArray(value) ? '['+key+']' : '.'+key)
    if (reserved.test(key) || ['__proto__','constructor','prototype'].includes(key)) throw Error(next+' 请移除凭据或保留字段')
    checkValue(item,next,depth+1)
  }
}

function isRecord(value:unknown):value is Fields {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

export function inputIssue(data:Fields) {
  try {
    checkValue(data,'$',0)
    if (new TextEncoder().encode(JSON.stringify(data)).length > 524288) return '输入超过 512 KiB，请分轮处理'
    function checkSources(raw:unknown,path:string) {
      if (!Array.isArray(raw)) throw Error(path+' 应为来源数组')
      raw.forEach((source,i) => {
        const where = path+'['+i+']'
        if (!isRecord(source)) throw Error(where+' 应为一条来源记录')
        for (const key of ['title','url','author','role','locator','text','published','updated_label','checked','sourceKey'])
          if (key in source && typeof source[key] !== 'string') throw Error(where+'.'+key+' 应为文字')
        try {
          const url = new URL(typeof source.url === 'string' ? source.url : '')
          if (!['http:','https:'].includes(url.protocol) || url.username || url.password) throw Error()
        } catch { throw Error(where+'.url 请填写公开原文链接') }
        for (const key of ['published','checked']) {
          const date = source[key]
          if (typeof date === 'string' && date && !Number.isFinite(Date.parse(date))) throw Error(where+'.'+key+' 日期格式有误')
        }
      })
    }
    if ('sources' in data) checkSources(data.sources,'$.sources')
    if ('stories' in data) {
      if (!Array.isArray(data.stories)) return '$.stories 应为事件数组，请使用「添加事件」或导入 JSON'
      data.stories.forEach((story,i) => {
        const path = '$.stories['+i+']'
        if (!isRecord(story)) throw Error(path+' 应为一条事件记录')
        if (!Array.isArray(story.sources) || !story.sources.length) throw Error(path+'.sources 请为事件添加来源')
        checkSources(story.sources,path+'.sources')
      })
    }
    if ((Array.isArray(data.stories) ? data.stories.length : 0)+(Array.isArray(data.sources) ? data.sources.length : 0)>100)
      return '事件与独立来源合计最多 100 条，请分轮处理'
    return ''
  } catch (e) {
    return (e as Error).message
  }
}

export function parseInputs(text:string, field = ''): {data?:Fields; error?:string} {
  let raw:unknown
  try { raw = JSON.parse(text) } catch (e) {
    const msg = (e as Error).message
    const point = msg.match(/position (\d+)/)
    const offset = point ? Number(point[1]) : text.length
    const lines = text.slice(0,offset).split('\n')
    return {error:'第 '+lines.length+' 行，第 '+(lines.at(-1)!.length+1)+' 列附近 JSON 格式错误，请检查引号、逗号和括号'}
  }
  const data = field ? {[field]:raw} : Array.isArray(raw) ? {stories:raw} : raw
  if (!isRecord(data)) return {error:'请提供输入对象或事件数组'}
  const error = inputIssue(data)
  return error ? {error} : {data}
}

/** Translate only paths in diagnostics produced by our own form validator. */
export function inputFeedback(issue:string) {
  const fields:Record<string,string>={
    title:'标题',url:'原文链接',author:'作者',published:'发布时间',role:'来源性质',locator:'证据位置',
    text:'原文摘录',checked:'核对时间',updated_label:'网页时间说明',sourceKey:'来源编号',
  }
  return issue.replace(/^\$((?:\.stories\[\d+\])?)(?:\.sources(?:\[(\d+)\])?)?(?:\.(\w+))? /,
    (_path,story,source,key)=>{
      const label=story?'事件 '+(Number(story.slice(9,-1))+1):''
      return [label,source!==undefined?'来源 '+(Number(source)+1):'',fields[key]||key].filter(Boolean).join(' · ')+' '
    }).trim()
}
