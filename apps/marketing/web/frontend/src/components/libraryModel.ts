import type { OutputNode } from '../lib/api'

export const isPdf = (name: string) => /\.pdf$/i.test(name)
export const displayName = (node: OutputNode) => node.meta?.title || node.name

export function matchesSearch(node: OutputNode, terms: string[]) {
  const { meta, path, tags } = node
  const text = [path, meta?.title, meta?.summary, meta?.platform, ...(meta?.tags ?? []), ...(tags ?? [])].join(' ').toLowerCase()
  return terms.every(term => text.includes(term))
}

/** Browse one level. Search and kind filters look through its subfolders. */
export function libraryResults(nodes: OutputNode[], query: string, filter: string, sort: string) {
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const dirs: OutputNode[] = []
  const files: OutputNode[] = []
  const recursive = !!terms.length || filter !== 'all'
  function visit(node: OutputNode) {
    if (node.type === 'dir') {
      if (filter === 'all' && (!terms.length || matchesSearch(node, terms))) dirs.push(node)
      if (recursive) node.children?.forEach(visit)
    } else if ((filter === 'all' || node.kind === filter || (filter === 'text' && isPdf(node.name)))
      && (!terms.length || matchesSearch(node, terms))) files.push(node)
  }
  nodes.forEach(visit)
  const compare = sort === 'name'
    ? (a: OutputNode, b: OutputNode) => displayName(a).localeCompare(displayName(b), 'zh-CN', { numeric: true })
    : (a: OutputNode, b: OutputNode) => (b.mtime ?? 0) - (a.mtime ?? 0)
  return { dirs: dirs.sort(compare), files: files.sort(compare), recursive }
}

export function fileSize(bytes?: number) {
  if (bytes === undefined) return ''
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KB'
  if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(1) + ' MB'
  return (bytes / 1024 ** 3).toFixed(1) + ' GB'
}

export function updated(seconds?: number) {
  if (!seconds) return ''
  return new Date(seconds * 1000).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short', hour12: false })
}

// Only folders created by the library have these exact prefixes and identifier lengths.
// Their real paths remain the navigation, authorization and download keys.
const libraryFolders: Record<string,string> = {
  发布素材:'导入素材',续作:'制作结果',分集:'分集成片',文字内审:'文字内审',录音:'整理录音',论文:'导入论文',
}
export function projectTitle(folder:string) {
  const match=/^(发布素材|文字内审|续作|分集|录音|论文)-([a-f0-9]+)$/.exec(folder)
  if(!match)return folder
  const expected:Record<string,number>={ 发布素材:24,文字内审:12,续作:32,分集:32,录音:32,论文:32 }
  return match[2].length===expected[match[1]]?libraryFolders[match[1]]:folder
}

export function projectLabels(projects:OutputNode[]) {
  const labels=new Map<string,string>()
  for(const project of projects){
    const title=projectTitle(project.name)
    if(project.meta?.title || title===project.name){
      labels.set(project.name,displayName(project))
      continue
    }
    const example=project.children?.find(child=>child.type==='file')?.name
    const date=updated(project.mtime)
    labels.set(project.name,[title,example,date].filter(Boolean).join(' · '))
  }
  const duplicates=new Map<string,number>()
  for(const value of labels.values())duplicates.set(value,(duplicates.get(value)??0)+1)
  let index=0
  for(const [name,value] of labels){
    if((duplicates.get(value)??0)>1)labels.set(name,value+' · '+(++index))
  }
  return labels
}

export function fileLabel(path:string) {
  const parts=path.split('/')
  const filename=parts.pop()||'未命名文件'
  return [filename,...parts.map(projectTitle)].join(' · ')
}

export function libraryError(reason:unknown) {
  return reason instanceof Error ? reason.message : '操作未确认，请刷新后核对原记录。'
}

export function batchTitle(name:string,index?:number) {
  if(!/^套图-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(name))return name
  return index!=null && index>=0?'套图 · 清单第 '+(index+1)+' 项':'批量套图'
}

export function transformationLabel(value:string) {
  const dimensions=/^居中裁切 v1 · 模板 (\d+×\d+)(?: · 单件调整 (\d+×\d+))? · Pillow\/\S+ Lanczos$/.exec(value)
  return dimensions?'居中裁切 · '+(dimensions[2]||dimensions[1]):value
}

function durationLabel(seconds:number) {
  if(seconds<1)return '不足 1 秒'
  const rounded=Math.round(seconds)
  const hours=Math.floor(rounded/3600)
  const minutes=Math.floor(rounded/60)%60
  const remainder=rounded%60
  const time=[hours && hours+' 小时',minutes && minutes+' 分',remainder && remainder+' 秒'].filter(Boolean).join(' ')
  return (rounded===seconds?'':'约 ')+time
}

/** The list receives a compact measurement string. Extract only dimensions and playback time. */
export function assetSummary(mime:string,measurement?:string) {
  const parts=measurement?.split(' · ')??[]
  const dimensions=parts.find(token=>/^\d+ × \d+$/.test(token))
  const duration=parts.find(token=>/^\d+(?:\.\d+)? 秒$/.test(token))
  const kind=mime.split('/')[0]
  const label=kind==='image'?'图片':kind==='video'?'视频':kind==='audio'?'录音':'文件'
  const time=duration && durationLabel(Number.parseFloat(duration))
  return [label,dimensions,time].filter(Boolean).join(' · ')
}
