import { useEffect, useState, type ComponentType } from 'react'
import { viewLoader } from '../lib/viewLoader'
import ViewNotice from './ViewNotice'

/** Only the import can be retried here. No editor or business action is replayed. */
export function deferredView<P extends object>(
  title: string,
  importView: () => Promise<{ default: ComponentType<P> }>,
  closeOverlay?: (props: P) => () => void,
) {
  const view = viewLoader(importView)
  return function DeferredView(props: P) {
    const [Loaded, setLoaded] = useState(view.current)
    const [failed, setFailed] = useState(false)
    useEffect(() => {
      if (Loaded || failed) return
      let active = true
      view.load().then((component) => {
        if (active) setLoaded(() => component)
      }, () => {
        if (active) setFailed(true)
      })
      return () => { active = false }
    }, [Loaded, failed])

    return Loaded
      ? <Loaded {...props} />
      : <ViewNotice title={title} failed={failed} retry={() => setFailed(false)} close={closeOverlay?.(props)} />
  }
}
