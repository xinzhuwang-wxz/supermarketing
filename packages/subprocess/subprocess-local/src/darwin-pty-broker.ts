/** Keep the Darwin PTY master and its existing local terminal owner alive beyond the host. */

import { Socket } from 'node:net'
import { Context } from '@deepseek-ai/cordis'
import type { SubprocessTerminalHandle, SubprocessTerminalSpawnSpec } from '@deepseek-ai/dsh-subprocess'
import { DARWIN_PTY_OUTPUT_FD } from './darwin-pty.ts'
import type { ManagedLocalTerminal, TerminalRequest, TerminalResponse } from './darwin-pty.ts'
import { serializeRunnerError } from './runner-protocol.ts'

interface LaunchRequest {
  spec: SubprocessTerminalSpawnSpec
  env: Record<string, string>
}

function send(response: TerminalResponse): Promise<void> {
  if (!process.connected || process.send === undefined) return Promise.resolve()
  return new Promise((resolve) => { process.send?.(response, () => { resolve() }) })
}

async function call(terminal: SubprocessTerminalHandle, request: TerminalRequest): Promise<unknown> {
  switch (request.method) {
    case 'write':
      await terminal.write(request.data)
      return
    case 'resize':
      await terminal.resize(request.cols, request.rows)
      return
    case 'inspectForeground': return await terminal.inspectForeground()
    case 'inspectActivity': return await terminal.inspectActivity()
    case 'signalForeground': return await terminal.signalForeground(request.signal)
    case 'terminate':
      await terminal.terminate()
      return await terminal.inspectActivity()
  }
}

/** Start one PTY when the parent sends its private launch request. */
export function runDarwinPtyBroker(): void {
  if (process.platform !== 'darwin' || !process.connected) throw new Error('Darwin PTY broker requires a private process lease')
  const output = new Socket({ fd: DARWIN_PTY_OUTPUT_FD, readable: false, writable: true })
  const context = new Context()
  let leased = true
  let closingNormally = false
  let terminal: ManagedLocalTerminal | undefined
  let tail = Promise.resolve()

  // The disconnect handler can revoke the lease during any await in launch.
  function hasLease(): boolean {
    return leased
  }

  function closeOnLeaseLoss(): void {
    leased = false
    if (closingNormally) return
    output.destroy()
    if (terminal !== undefined) {
      terminal.output.resume()
      terminal.terminateForHostExit()
      void terminal.terminate().catch(() => { process.exitCode = 1 })
    }
  }

  process.once('disconnect', closeOnLeaseLoss)
  output.on('error', () => {
    terminal?.output.unpipe(output)
    terminal?.output.resume()
  })

  const launch = async (request: LaunchRequest): Promise<void> => {
    try {
      // Preserve the requested host environment without leaking the runner bootstrap environment.
      const { LocalSubprocessRuntime } = await import('./index.ts')
      if (!hasLease()) return
      for (const key of Object.keys(process.env)) Reflect.deleteProperty(process.env, key)
      Object.assign(process.env, request.env)
      await context.plugin(LocalSubprocessRuntime)
      const runtime = context.subprocess as InstanceType<typeof LocalSubprocessRuntime>
      runtime.internals = { platform: 'darwin' }
      if (!hasLease()) return
      terminal = await runtime.spawnTerminal(request.spec) as ManagedLocalTerminal
      if (!hasLease()) {
        terminal.output.resume()
        terminal.terminateForHostExit()
        await terminal.terminate()
        return
      }
      terminal.output.pipe(output)
      const direct = terminal.done
      process.on('message', (incoming: unknown) => {
        const operation = incoming as TerminalRequest
        tail = tail.then(async () => {
          if (!hasLease() || terminal === undefined) return
          try {
            const result = await call(terminal, operation)
            if (operation.method === 'terminate') await outcome
            await send({ type: 'response', id: operation.id, result })
            if (operation.method === 'terminate' && process.connected) {
              closingNormally = true
              process.disconnect()
            }
          } catch (error) {
            await send({ type: 'response', id: operation.id, error: serializeRunnerError(error) })
          }
        })
      })
      const ready = send({ type: 'ready', pid: terminal.pid })
      const outcome = ready.then(() => direct).then(
        result => send({ type: 'outcome', outcome: result }),
        (error: unknown) => send({ type: 'outcome-error', error: serializeRunnerError(error) }),
      )
    } catch (error) {
      await send({ type: 'startup-error', error: serializeRunnerError(error) })
      if (process.connected) process.disconnect()
    }
  }
  process.once('message', (message) => { void launch(message as LaunchRequest) })
}
