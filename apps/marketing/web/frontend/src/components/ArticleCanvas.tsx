import { useLayoutEffect, useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { importMediaBatch } from '../lib/importMedia'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { articleBlocks, blockPatch, moveGroup, adjacentSlot, restyle, combineParagraphs, type ArticleBlock, type Placements } from '../lib/articleLayout'
import type { Draft } from '../lib/manuscripts'
import { renderArticleText } from './articleReading'
import './ArticleCanvas.css'

export type ArticleEdit = {
  patch: (fields: Partial<Draft>) => void
  checkpoint: () => void
  upload: (work: () => Promise<Partial<Draft>>) => void
}

type Props = {
  draft: Draft
  cover: string
  layout: Placements
  captions: Record<string,string>
  edit?: ArticleEdit
  clean?: boolean
  documentMode?: boolean
  author: string
  tags: string
  picture: (path:string, label:string, caption:string) => ReactNode
  download: (path:string, label:string) => ReactNode
}

function Field({ label, value, change, placeholder, single, finish, focus, onAdd }: {
  label:string
  value:string
  change:(value:string)=>void
  placeholder?:string
  single?:boolean
  finish?:()=>void
  focus?:boolean
  onAdd?: (start:number,end:number)=>void
}) {
  const ref=useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(()=>{
    const field=ref.current!
    const size=()=>{field.style.height='0px';field.style.height=field.scrollHeight+'px'}
    size()
    let width=field.clientWidth
    const observer=new ResizeObserver(()=>{
      if (width !== field.clientWidth) {width=field.clientWidth;size()}
    })
    observer.observe(field)
    return ()=>observer.disconnect()
  },[value])
  useLayoutEffect(()=>{if(focus) ref.current?.focus({ preventScroll:true })},[focus])
  return <textarea ref={ref} className="ac-field" aria-label={label} placeholder={placeholder} rows={1}
    value={value} onBlur={finish} onChange={e=>change(single ? e.target.value.replace(/[\r\n]+/g,' ') : e.target.value)}
    onKeyDown={(e)=>{
      if(e.nativeEvent.isComposing)return
      if(e.key==='Escape'){e.stopPropagation(); e.currentTarget.blur()}
      if(e.key==='Enter' && !e.shiftKey && (single || onAdd)){
        e.preventDefault()
        if(single)e.currentTarget.blur()
        else onAdd?.(e.currentTarget.selectionStart,e.currentTarget.selectionEnd)
      }
    }} />
}

// Keep the drop target mounted while moving the insertion marker. Replacing
// a heading's inner HTML mid-drag makes Chrome cancel the drop on that node.
function FormattedParagraph({ text, label, activate }: {
  text: string
  label: string
  activate?: () => void
}) {
  const html = useMemo(() => ({ __html: renderArticleText(text) }), [text])
  return <div className="ac-formatted" role={activate ? 'button' : undefined} tabIndex={activate ? 0 : undefined}
    aria-label={activate ? '编辑' + label : undefined}
    onClick={activate ? e => { if (!(e.target as Element).closest('a')) activate() } : undefined}
    onKeyDown={activate ? e => { if (e.key === 'Enter' && e.target === e.currentTarget) activate() } : undefined}
    dangerouslySetInnerHTML={html}/>
}

type ImageAction = { kind:'insert'; slot:number } | { kind:'cover' } | { kind:'replace'; path:string }
const dragType='application/x-supermarketing-block'
export default function ArticleCanvas({ draft,cover,layout,captions,edit,clean,author,tags,
  picture,download,documentMode }:Props) {
  const importScope = useWorkspaceScope()
  const input=useRef<HTMLInputElement>(null)

  const canvas=useRef<HTMLDivElement>(null)
  const dragging=useRef<number|null>(null)
  const [drop,setDrop]=useState<number>()
  const [menu,setMenu]=useState<number>()
  // An empty, focused block can temporarily exist before it has Markdown content.
  const [typing,setTyping]=useState<{
    blocks:ArticleBlock[]
    index:number
    body:string
    original:string
    focus:boolean
  }>()
  const active=edit && typing?.body===draft.body ? typing : undefined
  const blocks=active?.blocks ?? articleBlocks(draft,layout)
  const inline=draft.media.filter(path=>layout[path]!=null)
  const original = active?.original ?? draft.body
  // Keep untouched Markdown verbatim. The layout helper counts paragraphs,
  // but normalizing every paragraph here would also rewrite unrelated text.
  function documentPatch(next: ArticleBlock[], nextCover: string) {
    const result = blockPatch(next, nextCover)
    const lines = next.flatMap(block => block.kind === 'text' && block.text.trim() ? [block.text] : [])
    const raw = original.trim()
    const separators = raw.match(/\r?\n(?:[ \t]*\r?\n)+/g) ?? []
    const start = original.length - original.trimStart().length
    const text = lines.map((line, i) => (i ? separators[i - 1] ?? '\n\n' : '') + line).join('')
    result.body = text && raw ? original.slice(0, start) + text + original.slice(start + raw.length) : text
    const sameMedia = result.media.length === draft.media.length && result.media.every((path,i) => path === draft.media[i])
    if (sameMedia && nextCover === cover && inline.every(path => result.placements[path] === layout[path])) {
      return { body:result.body }
    }
    const retained = Object.entries(draft.captions ?? {}).filter(([path]) => path in result.placements)
    return draft.captions ? { ...result, captions:Object.fromEntries(retained) } : result
  }
  const apply=(next:ArticleBlock[])=>{
    if(!edit || next===blocks)return
    edit.checkpoint();setMenu(undefined);setTyping(undefined)
    edit.patch(documentPatch(next,cover))
  }
  function type(next:ArticleBlock[],index:number,focus=false){
    const result=documentPatch(next,cover)
    setTyping({ blocks:next,index,body:result.body,focus,original })
    if (active?.index !== index || active.focus) edit?.checkpoint()
    edit?.patch(result)
  }
  function move(index: number, slot: number) {
    const next = moveGroup(blocks, index, slot)
    if (next === blocks) return
    const destination = next.indexOf(blocks[index])
    apply(next)
    requestAnimationFrame(() => {
      const handle = canvas.current?.querySelector<HTMLElement>(
        '[data-ac-block="' + destination + '"] > .ac-handle > button')
      handle?.focus({ preventScroll:true })
      handle?.scrollIntoView({ block:'nearest', inline:'nearest' })
    })
  }
  function insertParagraph(slot:number,text=''){
    edit?.checkpoint()
    const next=blocks.slice()
    next.splice(slot,0,{ kind:'text',text })
    setMenu(undefined);type(next,slot,true)
  }
  function insertTable(slot:number) {
    insertParagraph(slot, '| 项目 | 数值 |\n| --- | --- |\n|  |  |')
  }
  function choose(action:ImageAction){
    setMenu(undefined)
    const picker=input.current
    if(!picker)return
    picker.multiple=action.kind==='insert'
    picker.onchange=()=>{
      const files=Array.from(picker.files??[])
      picker.value=''
      importImages(files, action)
    }
    picker.click()
  }
  function importImages(files:File[],action:ImageAction) {
    if(!files.length || !edit)return
    edit.upload(async()=>{
      if (files.some(f=>!f.type.startsWith('image/'))) throw Error('请选择图片文件')
      if(action.kind!=='insert' && files.length!==1) throw Error('换图时请选择一张图片')
      if (draft.media.length + (action.kind==='insert' ? files.length : Number(action.kind==='cover' && !cover)) > 32)
        throw Error('每篇最多 32 张图片')
      const body=new FormData()
      files.forEach(file=>body.append('files',file))
      const uploaded=await importMediaBatch(importScope, body)
      const paths=uploaded.files.map(f=>f.path)
      if(paths.length!==files.length || paths.some(p=>draft.media.includes(p)) || new Set(paths).size!==paths.length)
        throw Error('图片重复或导入不完整，请重新选择')
      const next=blocks.slice()
      if(action.kind==='cover')return documentPatch(next,paths[0])
      if(action.kind==='replace'){
        const idx=next.findIndex(b=>b.kind==='image' && b.path===action.path)
        if(idx<0)throw Error('找不到原图，请重新选择')
        next[idx]={ kind:'image',path:paths[0] }
        return documentPatch(next,cover)
      }
      next.splice(action.slot,0,...paths.map(path=>({ kind:'image' as const,path })))
      return documentPatch(next,cover)
    })
  }
  function slotAt(e:DragEvent){
    const all=canvas.current!.querySelectorAll<HTMLElement>('[data-ac-block]')
    for(let i=0;i<all.length;i++){
      const rect=all[i].getBoundingClientRect()
      if(e.clientY<rect.top+rect.height/2)return i
    }
    return all.length
  }
  function accept(e:DragEvent){
    return edit && (dragging.current!==null || e.dataTransfer.types.includes('Files'))
  }
  function startDrag(e: DragEvent, index: number) {
    if (!edit) return
    dragging.current=index
    setMenu(undefined)
    e.dataTransfer.effectAllowed='move'
    e.dataTransfer.setData(dragType,String(index))
    const el=e.currentTarget.closest<HTMLElement>('[data-ac-block]')
    if (el) e.dataTransfer.setDragImage(el,12,16)
  }
  function finishDrag(){dragging.current=null;setDrop(undefined)}
  const tool=(index:number,label:string)=>{
    const block=blocks[index]
    const up=adjacentSlot(blocks,index,-1), down=adjacentSlot(blocks,index,1)
    const combined=menu===index ? combineParagraphs(blocks,index) : blocks
    let insert=index+1
    if(block.kind==='text') while(blocks[insert]?.kind==='image') insert++
    return <div className="ac-handle"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setMenu(undefined)
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || menu !== index) return
        event.stopPropagation()
        setMenu(undefined)
        event.currentTarget.querySelector('button')?.focus()
      }}>
      <button type="button" draggable aria-expanded={menu === index} aria-label={'拖动'+label}
        aria-keyshortcuts="ArrowUp ArrowDown" title="拖动排序，点击打开菜单，或按 ↑ ↓ 移动"
        onDragStart={e=>startDrag(e,index)} onDragEnd={finishDrag}
        onClick={()=>setMenu(menu===index?undefined:index)}
        onKeyDown={(e)=>{
          if(e.key==='ArrowUp'||e.key==='ArrowDown'){
            e.preventDefault();move(index,adjacentSlot(blocks,index,e.key==='ArrowUp'?-1:1))
          }
        }}><span aria-hidden="true">⠿</span></button>
      {!documentMode && <button type="button" title="在下方添加" aria-label={label+'下方添加'}
        onClick={()=>setMenu(menu===index?undefined:index)}>+</button>}
      {menu===index && <div className="ac-menu" role="group" aria-label={label+'操作'}>
        <div className="ac-moves">
          <button disabled={up<0} onClick={()=>move(index,up)}>上移一格</button>
          <button disabled={down<0} onClick={()=>move(index,down)}>下移一格</button>
        </div>
        {block.kind === 'image' && <button onClick={()=>choose({ kind:'replace',path:block.path })}>替换图片</button>}
        {block.kind==='text' && <>
          {!/[\n|]/.test(block.text) && <div className="ac-formats">
            {['正文','二级标题','三级标题','引语'].map((name,i)=>
              <button key={name} onClick={()=>apply(restyle(blocks,index,['','## ','### ','> '][i]))}>{name}</button>)}
          </div>}
          {combined!==blocks && <button onClick={()=>apply(combined)}>并入上一段</button>}
        </>}
        <button onClick={()=>insertParagraph(insert)}>下方插入段落</button>
        <button onClick={()=>choose({ kind:'insert',slot:index+1 })}>下方插入图片</button>
        <button onClick={()=>insertTable(insert)}>下方插入表格</button>
        <button className="ac-remove" onClick={()=>apply(blocks.filter((_,i)=>i!==index))}>删除此块</button>
      </div>}
    </div>
  }
  useLayoutEffect(() => {
    if (menu !== undefined) canvas.current?.querySelector('.ac-menu')?.scrollIntoView({ block:'nearest' })
  }, [menu])
  let number=0
  return <>
    {edit && <input ref={input} hidden type="file" accept="image/*" aria-label="预览导入图片"/>}
    {cover ? <div className="ac-cover">
      {picture(cover,'封面','')}
      {!clean && <div>{edit && <button onClick={()=>choose({ kind:'cover' })}>更换封面</button>}{download(cover,'封面')}</div>}
    </div> : edit ? <button className="ac-add-cover" onClick={()=>choose({ kind:'cover' })}>＋ 添加封面</button> : null}
    <header><h3>{edit ? <Field label="预览标题" single value={draft.title} placeholder="填写标题" change={title=>edit.patch({ title })}/> : draft.title}</h3>
      <span className="mlp-author">{author}</span>
    </header>
    <div className={'ac-blocks'+(edit?' is-editable':'')} ref={canvas}
      onDragOver={(e)=>{
        if(!accept(e))return
        e.preventDefault();e.dataTransfer.dropEffect=dragging.current===null?'copy':'move'
        setDrop(slotAt(e))
        const view=canvas.current!.closest('article')!
        const rect=view.getBoundingClientRect()
        if(e.clientY<rect.top+50)view.scrollTop-=18
        if(e.clientY>rect.bottom-50)view.scrollTop+=18
      }}
      onDragLeave={(e)=>{if(!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget))setDrop(undefined)}}
      onDrop={(e)=>{
        if(!accept(e))return
        e.preventDefault()
        const slot=slotAt(e)
        if(dragging.current!==null)move(dragging.current,slot)
        else importImages(Array.from(e.dataTransfer.files),{ kind:'insert',slot })
        finishDrag()
      }}
      onClick={(e)=>{if(!(e.target as Element).closest('.ac-handle'))setMenu(undefined)}}>
      {blocks.map((block,index)=>{
        const marker=drop===index?' before':drop===blocks.length && index===blocks.length-1?' after':''
        if(block.kind==='image'){
          const path=block.path
          const ordinal=inline.indexOf(path)
          const label='正文图 '+(ordinal+1)
          return <figure key={path} data-ac-block={index} data-inline={ordinal} className={'ac-block'+marker} tabIndex={-1}>
            <div draggable={!!edit} onDragStart={e=>startDrag(e,index)} onDragEnd={finishDrag}
              title={edit ? '拖动图片调整位置，点击放大' : undefined}>
              {picture(path,label,captions[path] ?? '')}
            </div>
            {edit && tool(index,label)}
            {edit || captions[path] ? <figcaption>{edit ? <Field label={label+'图注'} placeholder="添加图注" value={captions[path]??''}
              change={value=>edit.patch({ captions:{ ...draft.captions,[path]:value } })}/> : captions[path]}</figcaption> : null}
            {!clean && <div className="ac-actions">{edit && <button onClick={()=>choose({ kind:'replace',path })}>替换图片</button>}{download(path,label)}</div>}
          </figure>
        }
        const n=++number
        const label='第 '+n+' 段'
        const prefix = /^(#{1,6}[ \t]+|>[ \t]*)/.exec(block.text)?.[0] ?? ''
        const link = /^\[([^\]\n]*)\](\(https?:\/\/[^\n]+\))$/i.exec(block.text)
        const framed = prefix && !block.text.includes('\n') ? prefix : ''
        const suffix = link ? ']' + link[2] : ''
        const displayed = link ? link[1] : block.text.slice(framed.length)
        const encode = (value:string) => link ? '[' + value + suffix : framed + value
        const style = framed.startsWith('#') ? 'heading' : framed.startsWith('>') ? 'quote' : link ? 'link' : ''
        const formatted = /[#*_~`[<>|]|^\s*(?:[-+]\s|\d+\.\s|-{3,}\s*$)|https?:\/\//im.test(block.text)
        const activate = () => setTyping({ blocks,index,body:draft.body,focus:true,original })
        return <div key={'p'+n} data-ac-block={index} data-paragraph={n} className={'mlp-paragraph ac-block'+marker}>
          {edit && tool(index,label)}
          {edit && (active?.index === index || !formatted)
            ? <div className="ac-input" data-style={style}>
              <Field label={'预览'+label} value={displayed} placeholder="输入正文" focus={active?.index===index && active.focus}
                finish={()=>setTyping(old=>old?.index===index?undefined:old)}
                onAdd={block.text.includes('|') ? undefined : (start,end)=>{
                  const next=blocks.slice()
                  next.splice(index,1,{ kind:'text',text:encode(displayed.slice(0,start)) },
                    { kind:'text',text:displayed.slice(end) })
                  type(next,index+1,true)
                }}
                change={(text)=>{
                  const next=blocks.slice()
                  next[index]={ kind:'text',text:encode(text) }
                  type(next,index)
                }}/>
            </div>
            : <>
              <FormattedParagraph text={block.text} label={label} activate={edit ? activate : undefined}/>
              {edit && /https?:\/\//i.test(block.text) && <button type="button" className="ac-link-edit"
                onClick={activate}>{link ? '编辑链接文字' : '编辑链接段落'}</button>}
            </>}
        </div>
      })}
    </div>
    {edit && <div className="ac-insert"><button onClick={()=>insertParagraph(blocks.length)}>＋ 段落</button>
      <button onClick={()=>choose({ kind:'insert',slot:blocks.length })}>＋ 图片</button><button onClick={()=>insertTable(blocks.length)}>＋ 表格</button></div>}
    {edit ? <div className="mlp-tags"><Field label="预览话题" single value={draft.tags} placeholder="添加话题" change={tags=>edit.patch({ tags })}/></div>
      : tags && <p className="mlp-tags">{tags}</p>}
  </>
}
