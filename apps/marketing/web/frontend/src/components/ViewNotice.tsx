import { useLayoutEffect, useRef } from 'react'
import { cycleDialogFocus } from '../lib/navigationFocus'
import './deferredView.css'

interface NoticeProps {
  title: string
  failed: boolean
  retry: () => void
  close?: () => void
}

export default function ViewNotice({ title, failed, retry, close }: NoticeProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const element = dialog.current
    if (!element) return
    element.showModal()
    return () => element.close()
  }, [])

  const content = <>
    {failed ? <div role="alert">
      <h2 className="sm-section-title">未能打开{title}</h2>
      <p>请检查网络后重试。若应用已更新，请先保存其他工作，再刷新页面。</p>
    </div> : <div role="status" aria-label={`正在打开${title}`}><div className="spinner" /></div>}
    <div className="sm-actions">
      {close && <button className="sm-btn" onClick={close}>取消</button>}
      {failed && <button className="sm-btn sm-btn--primary" onClick={retry}>重试加载</button>}
    </div>
  </>

  return close ? <dialog className="view-notice" ref={dialog} aria-label={title}
    onKeyDown={cycleDialogFocus} onCancel={(event) => { event.preventDefault(); close() }}
    onClick={(event) => {
      if (event.target !== event.currentTarget) return
      const box = event.currentTarget.getBoundingClientRect()
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) close()
    }}>
    {content}
  </dialog> : <div className="view-notice">{content}</div>
}
