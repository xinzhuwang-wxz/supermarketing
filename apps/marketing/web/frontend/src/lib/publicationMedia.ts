import { useLayoutEffect, useRef, useState } from 'react'
import { request } from './api'

type Review = { media: string[]; mediaHashes: string[] }
const changed = '素材内容已变化，原预检失效。请重新核对图片或视频。'

export async function reviewMedia(media: string[], expected?: string[], signal?: AbortSignal) {
  const review = await request<Review>('/api/publish-media/review', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
    body: JSON.stringify({ media, mediaHashes: expected }),
  })
  if (JSON.stringify(review.media) !== JSON.stringify(media) ||
      !Array.isArray(review.mediaHashes) || review.mediaHashes.length !== media.length ||
      review.mediaHashes.some((hash, index) => !/^[a-f0-9]{64}$/.test(hash) || expected && hash !== expected[index])) {
    throw Error(changed)
  }
  return review.mediaHashes
}

/** Only a response for the current ordered attachment list can authorize preview or submission. */
export function usePublicationMedia(media: string[]) {
  const key = JSON.stringify(media)
  const [revision, setRevision] = useState(0)
  const [state, setState] = useState<{ key: string; hashes?: string[]; error?: string; signal?: AbortSignal }>()
  const controller = useRef<AbortController | undefined>(undefined)
  const [previous, setPrevious] = useState(key)
  if (key !== previous) {
    setPrevious(key)
    setState(undefined)
  }
  useLayoutEffect(() => {
    const active = new AbortController()
    controller.current = active
    const selected: string[] = JSON.parse(key)
    if (selected.length) {
      void reviewMedia(selected, undefined, active.signal).then(hashes => {
        if (!active.signal.aborted) setState({ key, hashes, signal: active.signal })
      }).catch(error => {
        if (!active.signal.aborted) setState({ key, error: error instanceof Error ? error.message : changed })
      })
    }
    return () => active.abort()
  }, [key, revision])
  const current = state?.key === key ? state : undefined
  const invalidate = (message: string) => setState({ key, error: message })
  async function verify() {
    const signal = controller.current?.signal
    if (!current?.hashes || !signal || signal.aborted || current.signal !== signal) return false
    try {
      await reviewMedia(media, current.hashes, signal)
      return !signal?.aborted
    } catch (error) {
      if (!signal?.aborted) invalidate(error instanceof Error ? error.message : changed)
      return false
    }
  }
  return { ...current, verify, invalidate, refresh: () => {
    controller.current?.abort()
    setState(undefined)
    setRevision(n => n + 1)
  } }
}
