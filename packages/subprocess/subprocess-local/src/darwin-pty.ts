/** Client for a detached Darwin terminal owner. One byte pipe carries terminal output. */

import { spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import type { Readable } from 'node:stream'
import type {
  SubprocessOutcome,
  SubprocessTerminalActivity,
  SubprocessTerminalForeground,
  SubprocessTerminalHandle,
  SubprocessTerminalSignal,
  SubprocessTerminalSpawnSpec,
} from '@deepseek-ai/dsh-subprocess'
import { runnerEnvironment, runnerInvocationAvailable, spawnRunnerInvocation } from './runner-launch.ts'
import { deserializeRunnerError } from './runner-protocol.ts'
import type { SerializedRunnerError } from './runner-protocol.ts'

/** Selects the detached Darwin terminal broker. */
export const DARWIN_PTY_SELECTION = 'darwin-pty'
/** Descriptor carrying terminal output bytes separately from control messages. */
export const DARWIN_PTY_OUTPUT_FD = 4
/** Terminal operation with an ID that pairs it with the broker reply. */
export type TerminalRequest = { id: number } & (
  | { method: 'write'; data: string }
  | { method: 'resize'; cols: number; rows: number }
  | { method: 'signalForeground'; signal: SubprocessTerminalSignal }
  | { method: 'inspectForeground' | 'inspectActivity' | 'terminate' }
)
type RequestFields = TerminalRequest extends infer Request
  ? Request extends { id: number } ? Omit<Request, 'id'> : never
  : never

/** Broker lifecycle notification or reply to an individual terminal operation. */
export type TerminalResponse =
  | { type: 'ready'; pid: number }
  | { type: 'startup-error' | 'outcome-error'; error: SerializedRunnerError }
  | { type: 'outcome'; outcome: SubprocessOutcome }
  | { type: 'response'; id: number; result?: unknown; error?: SerializedRunnerError }

/** Terminal handle whose host can drop the broker lease synchronously during shutdown. */
export interface ManagedLocalTerminal extends SubprocessTerminalHandle {
  terminateForHostExit(): void
}

/**
 * Confirm the private runner entry before choosing the Darwin terminal path.
 * @returns True on macOS when the broker entry is available.
 */
export function probeDarwinPty(): boolean {
  try { return process.platform === 'darwin' && runnerInvocationAvailable() }
  catch { return false }
}

type Pending = ReturnType<typeof Promise.withResolvers<unknown>>

class DarwinTerminalProxy implements ManagedLocalTerminal {
  pid = 0
  readonly output: Readable
  readonly done: Promise<SubprocessOutcome>
  readonly started: Promise<void>
  readonly ownerExit: Promise<void>

  private readonly ready = Promise.withResolvers<void>()
  private readonly outcome = Promise.withResolvers<SubprocessOutcome>()
  private readonly requests = new Map<number, Pending>()
  private nextRequest = 0
  private finishing: Promise<void> | undefined
  private finalActivity: SubprocessTerminalActivity | undefined

  constructor(
    private readonly child: ChildProcess,
    private readonly onQuiescence: (terminal: ManagedLocalTerminal) => void,
  ) {
    this.output = child.stdio[DARWIN_PTY_OUTPUT_FD] as Readable
    this.output.on('error', () => {})
    this.ownerExit = new Promise<void>((resolve) => {
      child.once('exit', () => { resolve() })
      child.once('error', () => { resolve() })
    })
    this.started = this.ready.promise
    this.done = this.outcome.promise
    void this.done.catch(() => {})
    void this.started.catch(() => {})
    child.on('message', (message) => { this.receive(message as TerminalResponse) })
    child.once('error', (error) => { this.fail(error) })
    child.once('disconnect', () => { this.fail(new Error('Darwin terminal broker transport closed')) })
    child.once('exit', (code, signal) => { this.fail(new Error(`Darwin terminal broker exited (${signal ?? code})`)) })
  }

  private receive(message: TerminalResponse): void {
    switch (message.type) {
      case 'ready':
        this.pid = message.pid
        this.ready.resolve()
        break
      case 'startup-error':
        this.ready.reject(deserializeRunnerError(message.error))
        break
      case 'outcome':
        this.outcome.resolve(message.outcome)
        break
      case 'outcome-error':
        this.outcome.reject(deserializeRunnerError(message.error))
        break
      case 'response': {
        const pending = this.requests.get(message.id)
        this.requests.delete(message.id)
        if (message.error !== undefined) pending?.reject(deserializeRunnerError(message.error))
        else pending?.resolve(message.result)
        break
      }
    }
  }

  private fail(error: Error): void {
    this.ready.reject(error)
    this.outcome.reject(error)
    for (const request of this.requests.values()) request.reject(error)
    this.requests.clear()
  }

  private send(request: RequestFields): Promise<unknown> {
    if (request.method !== 'terminate' && this.finishing !== undefined) {
      return Promise.reject(new Error('terminal process has exited'))
    }
    if (!this.child.connected) return Promise.reject(new Error('Darwin terminal broker transport closed'))
    const pending = Promise.withResolvers<unknown>()
    const id = ++this.nextRequest
    this.requests.set(id, pending)
    this.child.send({ ...request, id }, (error) => {
      if (error !== null) {
        this.requests.delete(id)
        pending.reject(error)
      }
    })
    return pending.promise
  }

  async write(data: string): Promise<void> { await this.send({ method: 'write', data }) }
  async resize(cols: number, rows: number): Promise<void> { await this.send({ method: 'resize', cols, rows }) }
  async signalForeground(signal: SubprocessTerminalSignal): Promise<number> {
    return await this.send({ method: 'signalForeground', signal }) as number
  }
  async inspectForeground(): Promise<SubprocessTerminalForeground | undefined> {
    if (this.finishing !== undefined) { await this.finishing; return undefined }
    return await this.send({ method: 'inspectForeground' }) as SubprocessTerminalForeground | undefined
  }
  async inspectActivity(): Promise<SubprocessTerminalActivity> {
    if (this.finishing !== undefined) {
      await this.finishing
      if (this.finalActivity !== undefined) return this.finalActivity
    }
    return await this.send({ method: 'inspectActivity' }) as SubprocessTerminalActivity
  }

  terminate(): Promise<void> {
    this.finishing ??= this.started.then(
      () => this.send({ method: 'terminate' }),
      async () => { this.terminateForHostExit(); await this.ownerExit },
    ).then((activity) => {
      this.finalActivity = activity as SubprocessTerminalActivity | undefined
      this.onQuiescence(this)
    }).catch((error: unknown) => {
      this.finishing = undefined
      throw error
    })
    return this.finishing
  }

  cancelStartup(reason: unknown): void {
    this.ready.reject(reason)
    this.output.destroy()
    this.terminateForHostExit()
  }

  terminateForHostExit(): void {
    if (this.child.connected) this.child.disconnect()
  }
}

/**
 * Start one detached broker whose lease remains open until terminal release.
 * @param spec - Terminal command, settings and optional startup cancellation signal.
 * @param env - Target environment sent to the broker in place of the environment in the spec.
 * @param onQuiescence - Called with the handle when terminal termination succeeds.
 * @returns The handle and a readiness promise that waits for broker exit on startup failure.
 * @throws If the signal is already aborted or the broker cannot be launched synchronously.
 */
export function launchDarwinPty(
  spec: SubprocessTerminalSpawnSpec,
  env: Record<string, string>,
  onQuiescence: (terminal: ManagedLocalTerminal) => void,
): { terminal: ManagedLocalTerminal; ready: Promise<void> } {
  spec.signal?.throwIfAborted()
  const invocation = spawnRunnerInvocation()
  const [executable, ...args] = invocation
  const child = spawn(executable, args, {
    detached: true,
    env: runnerEnvironment(DARWIN_PTY_SELECTION, invocation),
    stdio: ['ignore', 'ignore', 'ignore', 'ipc', 'pipe'],
    serialization: 'advanced',
  })
  const proxy = new DarwinTerminalProxy(child, onQuiescence)
  const onAbort = (): void => { proxy.cancelStartup(spec.signal?.reason) }
  spec.signal?.addEventListener('abort', onAbort, { once: true })
  const ready = (async () => {
    try {
      const { signal: _, ...launch } = spec
      child.send({ spec: { ...launch, env }, env }, (error) => {
        if (error !== null) proxy.terminateForHostExit()
      })
      await proxy.started
      spec.signal?.throwIfAborted()
    } catch (error) {
      proxy.cancelStartup(error)
      await proxy.ownerExit
      spec.signal?.throwIfAborted()
      throw error
    } finally {
      spec.signal?.removeEventListener('abort', onAbort)
    }
  })()
  return { terminal: proxy, ready }
}
