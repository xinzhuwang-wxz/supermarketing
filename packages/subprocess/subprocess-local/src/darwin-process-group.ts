/** Native membership inspection for a process group anchored by its runner. */

import { createLazyRequire } from '@deepseek-ai/dsh-lazy-require'
import { getSystemErrorName } from 'node:util'

const requireKoffi = createLazyRequire<typeof import('koffi')['default']>('koffi', import.meta.url)

// Darwin sys/proc_info.h.
const PROC_PGRP_ONLY = 2
const PID_BYTES = 4

/** Checks for members other than the anchor and signals the whole group, including the anchor. */
export interface DarwinProcessGroup {
  hasMembers(): boolean
  signal(signal: 'SIGTERM' | 'SIGKILL'): void
}

/**
 * Read kernel membership, including zombies, without signaling the named group.
 * A valid empty read is distinct from a native error.
 * @param group - Positive process group ID to inspect.
 * @returns A reader that lists current member PIDs on each call and throws on a failed read.
 */
export function openDarwinGroupSnapshot(group: number): () => number[] {
  if (process.platform !== 'darwin') throw new Error('Darwin process groups require macOS')
  if (!Number.isSafeInteger(group) || group <= 0 || group > 0x7fffffff) throw new Error('Invalid process group')
  const koffi = requireKoffi()
  const library = koffi.load('/usr/lib/libproc.dylib')
  const listPids = library.func('int proc_listpids(uint32_t type, uint32_t kind, void *pids, int size)')
  let pids = Buffer.alloc(32 * PID_BYTES)
  return () => {
    let bytes: number
    for (;;) {
      koffi.errno(0)
      const count: unknown = listPids(PROC_PGRP_ONLY, group, pids, pids.length)
      const errno = koffi.errno()
      if (typeof count !== 'number' || count < 0 || (count === 0 && errno !== 0) || count > pids.length || count % PID_BYTES !== 0) {
        throw new Error(`proc_listpids: ${errno > 0 ? getSystemErrorName(-errno) : 'incomplete result'}`)
      }
      bytes = count
      if (bytes < pids.length) break
      pids = Buffer.alloc(pids.length * 2)
    }
    const members: number[] = []
    for (let offset = 0; offset < bytes; offset += PID_BYTES) {
      const pid = pids.readInt32LE(offset)
      if (pid > 0) members.push(pid)
    }
    return members
  }
}

/**
 * Bind signaling to the caller's current, privately anchored group.
 * The caller must be the process group leader; a PID from another process is never accepted.
 * @returns A group handle for the calling anchor.
 */
export function openDarwinProcessGroup(): DarwinProcessGroup {
  if (process.platform !== 'darwin') throw new Error('Darwin process groups require macOS')
  const system = requireKoffi().load(null)
  const getProcessGroup = system.func('int getpgrp()')
  const group = process.pid
  if (getProcessGroup() !== group) throw new Error('Darwin process owner must anchor a private process group')
  const snapshot = openDarwinGroupSnapshot(group)

  return {
    hasMembers(): boolean {
      const members = snapshot()
      // Keep zombies until the kernel removes them. Looking up each PID later
      // could miss a descendant born after the snapshot and before its parent exits.
      if (!members.includes(group)) throw new Error('Darwin process group snapshot did not include its anchor')
      return members.some(pid => pid !== group)
    },
    signal(signal): void {
      // PID 0 selects the caller's own group while the anchor is still alive.
      process.kill(0, signal)
    },
  }
}
