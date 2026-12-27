import { useLayoutEffect, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { importMediaBatch } from '../lib/importMedia'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { articleBlocks, blockPatch, moveBlock, type ArticleBlock, type Placements } from '../lib/articleLayout'
import type { Draft } from '../lib/manuscripts'
import { renderMarkdown } from '../lib/sanitize'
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

type ImageAction = { kind:'insert'; slot:number } | { kind:'cover' } | { kind:'replace'; path:string }
const dragType='application/x-supermarketing-block'
export default function ArticleCanvas({ draft,cover,layout,captions,edit,clean,author,tags,picture,download }:Props) {
  const importScope = useWorkspaceScope()
  const input=useRef<HTMLInputElement>(null)

  const canvas=useRef<HTMLDivElement>(null)
  const dragging=useRef<number|null>(null)
  const [drop,setDrop]=useState<number>()
  const [menu,setMenu]=useState<number>()
  // An empty, focused block can temporarily exist before it has Markdown content.
  const [typing,setTyping]=useState<{ blocks:ArticleBlock[]; index:number; body:string; focus:boolean }>()
  const active=edit && typing?.body===draft.body ? typing : undefined
  const blocks=active?.blocks ?? articleBlocks(draft,layout)
  const inline=draft.media.filter(path=>layout[path]!=null)
  const apply=(next:ArticleBlock[])=>{
    if(!edit || next===blocks)return
    edit.checkpoint();setMenu(undefined);setTyping(undefined)
    edit.patch(blockPatch(next,cover))
  }
  function type(next:ArticleBlock[],index:number,focus=false){
    const result=blockPatch(next,cover)
    setTyping({ blocks:next,index,body:result.body,focus })
    edit?.patch(result)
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
      if(action.kind==='cover')return blockPatch(next,paths[0])
      if(action.kind==='replace'){
        const idx=next.findIndex(b=>b.kind==='image' && b.path===action.path)
        if(idx<0)throw Error('找不到原图，请重新选择')
        next[idx]={ kind:'image',path:paths[0] }
        return { ...blockPatch(next,cover),captions:{ ...draft.captions,[paths[0]]:captions[action.path] ?? '' } }
      }
      next.splice(action.slot,0,...paths.map(path=>({ kind:'image' as const,path })))
      return blockPatch(next,cover)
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
  const tool=(index:number,label:string)=><div className="ac-handle">
    <button type="button" draggable aria-label={'拖动'+label} title="拖动排序，或点击打开操作菜单"
      onDragStart={e=>startDrag(e,index)} onDragEnd={finishDrag}
      onClick={()=>setMenu(menu===index?undefined:index)}
      onKeyDown={(e)=>{
        if(e.key==='ArrowUp'||e.key==='ArrowDown'){
          e.preventDefault();apply(moveBlock(blocks,index,e.key==='ArrowUp'?index-1:index+2))
        }
      }}><span aria-hidden="true">⠿</span></button>
    <button type="button" title="在下方添加" aria-label={label+'下方添加'} onClick={()=>setMenu(menu===index?undefined:index)}>+</button>
    {menu===index && <div className="ac-menu" onBlur={(e)=>{if(!e.currentTarget.parentElement?.contains(e.relatedTarget))setMenu(undefined)}}>
      <button onClick={()=>insertParagraph(index+1)}>下方插入段落</button>
      <button onClick={()=>choose({ kind:'insert',slot:index+1 })}>下方插入图片</button>
      <button onClick={()=>insertTable(index+1)}>下方插入表格</button>
      <button disabled={!index} onClick={()=>apply(moveBlock(blocks,index,index-1))}>上移一格</button>
      <button disabled={index===blocks.length-1} onClick={()=>apply(moveBlock(blocks,index,index+2))}>下移一格</button>
      <button className="ac-remove" onClick={()=>apply(blocks.filter((_,i)=>i!==index))}>删除此块</button>
    </div>}
  </div>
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
        if(dragging.current!==null)apply(moveBlock(blocks,dragging.current,slot))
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
        return <div key={'p'+n} data-ac-block={index} data-paragraph={n} className={'mlp-paragraph ac-block'+marker}>
          {edit && tool(index,label)}
          {edit && (active?.index===index || !/[#*_~`[<>|]|^\s*(?:[-+]|\d+\.)\s/m.test(block.text))
            ? <Field label={'预览'+label} value={block.text} placeholder="输入正文" focus={active?.index===index && active.focus}
              finish={()=>setTyping(old=>old?.index===index?undefined:old)}
              onAdd={block.text.includes('|') ? undefined : (start,end)=>{
                const next=blocks.slice()
                next.splice(index,1,{ kind:'text',text:block.text.slice(0,start) },{ kind:'text',text:block.text.slice(end) })
                type(next,index+1,true)
              }}
              change={(text)=>{
                const next=blocks.slice();next[index]={ kind:'text',text };type(next,index)
              }}/>
            : <div className="ac-formatted" role={edit?'button':undefined} tabIndex={edit?0:undefined}
              aria-label={edit?'编辑'+label:undefined}
              onClick={edit?(e)=>{e.preventDefault();setTyping({ blocks,index,body:draft.body,focus:true })}:undefined}
              onKeyDown={edit?(e)=>{if(e.key==='Enter')setTyping({ blocks,index,body:draft.body,focus:true })}:undefined}
              dangerouslySetInnerHTML={{ __html:renderMarkdown(block.text,true) }}/>}
        </div>
      })}
    </div>
    {edit && <div className="ac-insert"><button onClick={()=>insertParagraph(blocks.length)}>＋ 段落</button>
      <button onClick={()=>choose({ kind:'insert',slot:blocks.length })}>＋ 图片</button><button onClick={()=>insertTable(blocks.length)}>＋ 表格</button></div>}
    {edit ? <div className="mlp-tags"><Field label="预览话题" single value={draft.tags} placeholder="添加话题" change={tags=>edit.patch({ tags })}/></div>
      : tags && <p className="mlp-tags">{tags}</p>}
  </>
}
