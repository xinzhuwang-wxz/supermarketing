import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import './AuthorVoice.css'

type Fields = { voice: string; examples: string; reference: string }
type Props = Fields & {
  accountId: string
  bindingGeneration: number
  revision: number
  platform: string
  onChange: (patch: Partial<Fields>) => void
}
const separator = '\n\n---\n\n'
const btn = 'btn btn-sm'
const samplesOf = (text: string) => text.split(/^---[ \t]*\r?$/m).map(s => s.trim()).filter(Boolean)
const post = <T,>(name: string, data: object, signal: AbortSignal) =>
  request<T>('/api/author-voice/' + name, { method: 'POST', headers: { 'Content-Type':'application/json' },
    body: JSON.stringify(data), signal })

/** All changes are drafts until AuthorOperations saves the account profile. */
export default function AuthorVoice(props: Props) {
  return <VoiceEditor key={props.accountId} {...props} />
}

function VoiceEditor({ voice, examples, reference, platform, accountId, bindingGeneration, revision, onChange }: Props) {
  const [pool, setPool] = useState<{ id:string;title:string }[]>()
  const source = '/api/author-operations/' + accountId + '/voice-samples?bindingGeneration=' + bindingGeneration + '&revision=' + revision
  const [link, setLink] = useState('')
  const [works, setWorks] = useState<{ url:string;title:string }[]>([])
  const profiles = [...new Set(reference.match(
    /https:\/\/(?:www\.)?(?:xiaohongshu\.com\/user\/profile|douyin\.com\/user)\/[A-Za-z0-9_-]+/g,
  ) ?? [])]
  const refs = useRef<HTMLDetailsElement>(null)
  const [text, setText] = useState('')
  const [picked,setPicked] = useState<string[]>()
  const [draft,setDraft] = useState('')
  const [busy,setBusy] = useState('')
  const [error,setError] = useState('')
  const [note,setNote] = useState('')
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])
  const samples = samplesOf(examples)
  const selected = picked ? samples.filter(s => picked.includes(s)) : samples.slice(0,10)

  async function run(label: string, callback: (signal: AbortSignal) => Promise<void>) {
    if (busy) return
    const controller = new AbortController()
    abort.current = controller
    setBusy(label); setError(''); setNote('')
    try { await callback(controller.signal) }
    catch (e) { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : '操作未完成，请重试') }
    finally { if (!controller.signal.aborted) setBusy('') }
  }

  function replaceExamples(value: string) {
    if (value.length > 16000) throw Error('参考范文合计最多 16000 字，请先截取代表段落。')
    if (samplesOf(value).length > 50) throw Error('最多保留 50 篇参考范文。')
    onChange({ examples:value }); setPicked(undefined); setDraft(''); setNote(''); setError('')
  }

  function add(values: string[]) {
    const next = [...new Set([...samples,...values.flatMap(samplesOf)])]
    if (next.length === samples.length) throw Error('没有新增内容，请检查空白或重复的范文。')
    replaceExamples(next.join(separator))
    setNote('已添加 ' + (next.length-samples.length) + ' 篇。保存配置后，这些范文会供账号后续创作参考。')
  }

  function readArticle(url: string) {
    setLink(url.split('?')[0])
    setText('')
    if (refs.current) refs.current.open = true
    void run('正在读取公开正文…',async (signal)=>{
      const result=await post<{ text:string }>('article',{ url },signal)
      if (!signal.aborted) setText(result.text)
    })
  }

  function analyze() {
    void run('正在分析写作风格…',async (signal) => {
      if (selected.length === 0 || selected.length > 10) throw Error('请选择 1 至 10 篇范文。')
      const result = await post<{ voice:string;sampleCount:number }>('analyze',{ platform,samples:selected,accountId,bindingGeneration,revision },signal)
      if (!signal.aborted) {
        setDraft(result.voice)
        setNote('已分析 ' + result.sampleCount + ' 篇，核对后可编辑并应用。当前账号口吻尚未改变。')
      }
    })
  }

  return <div className="author-voice">
    <label>账号口吻<textarea className="field" maxLength={2000} rows={3} value={voice}
      placeholder="例如用第一人称记录亲历，以具体细节开头" onChange={e=>onChange({ voice:e.target.value })} /></label>
    <label>参考账号与借鉴点<textarea className="field" maxLength={2000} rows={2} value={reference}
      placeholder="每行填写账号名称、主页链接和借鉴点" onChange={(e)=>{setWorks([]);onChange({ reference:e.target.value })}}/></label>
    {profiles.length>0 && <div className="av-pool">
      <small>支持读取小红书和抖音的前 5 个不同主页，每个最多 10 篇。抖音优先展示近 90 天作品，小红书按主页顺序展示。</small>
      {profiles.slice(0,5).map((url,index)=><button key={url} className={btn} disabled={!!busy}
        onClick={()=>{
          if (refs.current) refs.current.open = true
          setWorks([])
          void run('正在读取对标主页…',async (signal)=>{
            const data=await post<{ posts:{ url:string;title:string }[] }>('profile',{ url },signal)
            if (!signal.aborted) setWorks(data.posts)
          })
        }}>查看主页 {index+1} 的公开作品 · {url.includes('douyin.com')?'抖音':'小红书'}</button>)}
    </div>}
    <details ref={refs}>
      <summary>参考范文与口吻学习 · {samples.length} 篇</summary>
      <fieldset disabled={!!busy}>
        <label>参考范文<textarea className="field" value={examples} rows={5}
          placeholder="粘贴范文，多篇用单独一行 --- 分开" onChange={(e)=>{
            try { replaceExamples(e.target.value) } catch (err) {setError((err as Error).message)}
          }}/></label>
        <small>每篇用单独一行 --- 分开，最多 50 篇。已用 {examples.length} / 16000 字。</small>
        <div className="ms-row">
          <button className={btn} onClick={()=>pool ? setPool(undefined) : run('读取稿库中…',async (signal)=>{
            const result=await request<{ items:{ id:string;title:string }[] }>(source, { signal })
            if (!signal.aborted) setPool(result.items)
          })}>{pool?'收起稿库':'从稿库选范文'}</button>
          <label className="av-file">导入文本文件<input type="file" multiple accept=".txt,.md,.markdown,text/plain,text/markdown" onChange={(e)=>{
            const files=Array.from(e.target.files ?? []); e.target.value=''
            if (files.length) void run('读取文件中…',async (signal)=>{
              if (files.length>10 || files.some(f=>f.size>65536 || !/\.(txt|md|markdown)$/i.test(f.name))) {
                throw Error('一次最多 10 个 UTF-8 文本或 Markdown 文件，每个不超过 64 KB。')
              }
              const input=await Promise.all(files.map(f=>f.text()))
              if (input.some(s=>s.includes('\u0000') || s.includes('\uFFFD'))) throw Error('请使用 UTF-8 编码的文本文件。')
              if (!signal.aborted) add(input)
            })
          }}/></label>
        </div>
        {pool && <div className="av-pool">
          {!pool.length && <small>稿库暂无可选原稿。</small>}
          {pool.map(item=><button className={btn} key={item.id} onClick={()=>run('添加中…',async(signal)=>{
            const result=await request<{ items:{ id:string;title:string;body:string }[] }>(
              source+'&manuscriptId='+encodeURIComponent(item.id), { signal })
            const sample = result.items.find(row => row.id === item.id)
            if (!signal.aborted && sample) add([sample.title+'\n'+sample.body])
          })}>＋ {item.title}</button>)}
        </div>}
        <div className="ao-line">
          <label>公开作品链接<input className="field" type="url" value={link} placeholder="小红书、抖音或公众号文章完整链接"
            onChange={(e)=>{setLink(e.target.value); setText('')}}/></label>
          <button className={btn} disabled={!link.trim()} onClick={()=>readArticle(link.trim())}>读取正文</button>
        </div>
        <small>链接读取支持小红书、抖音和公众号文章。其他平台可粘贴范文或从稿库选择。</small>
        {works.length>0 && <div className="av-pool">
          <small>选择一篇作品读取公开正文，核对后再加入范文。</small>
          {works.map(work=><button key={work.url} className={btn} onClick={()=>readArticle(work.url)}>{work.title}</button>)}
        </div>}
        {text && <div>
          <label>核对公开正文<textarea className="field" rows={5} value={text} onChange={e=>setText(e.target.value)}/></label>
          <button className={btn} onClick={()=>run('添加中…',async()=>{add([text]);setText('');setLink('')})}>加入范文</button>
        </div>}
        {samples.length>0 && <div className="av-pool">
          {samples.map((s,i)=><label className="ao-check" key={i}>
            <input type="checkbox" checked={selected.includes(s)} disabled={!selected.includes(s)&&selected.length>=10}
              onChange={(e)=>{setPicked(e.target.checked?[...selected,s]:selected.filter(t=>t!==s));setDraft('');setNote('')}}/>
            <span>{i+1}. {s.slice(0,55)}{s.length>55?'…':''}</span></label>)}
        </div>}
        <small>分析会把勾选的 1 至 10 篇范文发送到当前写作模型。仅使用有权分享的内容。保存的全部范文将用于该账号后续写作。</small>
        <div><button className={btn} disabled={!selected.length || selected.length>10} onClick={analyze}>
          分析写作风格 · {selected.length} 篇</button></div>
      </fieldset>
      {busy && <div className="ms-row" role="status">{busy}<button className={btn}
        onClick={()=>{abort.current?.abort();setBusy('')}}>取消</button></div>}
      {error && <p role="alert">{error}</p>}
      {note && <p role="status">{note}</p>}
      {draft && <div className="ao-result">
        <label>口吻建议 · 可编辑<textarea className="field" rows={8} maxLength={2000} value={draft}
          onChange={e=>setDraft(e.target.value)}/></label>
        <div className="ms-row"><button className={btn+' btn-primary'} disabled={!!busy||!draft.trim()} onClick={()=>{
          onChange({ voice:draft.trim() }); setDraft(''); setNote('已填入账号口吻。点击下方保存配置后生效。')
        }}>应用到账号口吻</button>
        <button className={btn} onClick={()=>{setDraft('');setNote('')}}>放弃建议</button></div>
      </div>}
    </details>
  </div>
}
