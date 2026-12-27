/** Parent-side owner of an ordinary Darwin subprocess and its private group. */

import { spawn } from 'node:child_process'
import type { ChildProcess, StdioOptions } from 'node:child_process'
import { createInterface } from 'node:readline'
import type { Duplex } from 'node:stream'
import { setTimeout as delay } from 'node:timers/promises'
import type { SubprocessOutcome, SubprocessSpawnSpec } from '@deepseek-ai/dsh-subprocess'
import { controlPipe } from './control-spawn.ts'
import { DARWIN_ANCHOR_SELECTION, DARWIN_EXEC_SELECTION, DARWIN_STARTUP_FD } from './darwin-job-runner.ts'
import type { DarwinStartup } from './darwin-job-runner.ts'
import { openDarwinGroupSnapshot } from './darwin-process-group.ts'
import type { ManagedProcessLaunch } from './managed-owner.ts'
import { runnerEnvironment, runnerInvocationAvailable, runnerStdio, spawnRunnerInvocation } from './runner-launch.ts'
import type { RunnerInvocation } from './runner-launch.ts'
import { deserializeRunnerError } from './runner-protocol.ts'
import type { SerializedRunnerError } from './runner-protocol.ts'

const FORCE_SETTLEMENT_LIMIT_MS = 10_000

/**
 * Check that the native observer and the concrete runner entry can be loaded.
 * @returns True on macOS if a native group read succeeds and the runner is available.
 */
export function probeDarwinJob(): boolean {
  if (process.platform !== 'darwin') return false
  try {
    openDarwinGroupSnapshot(process.pid)()
    return runnerInvocationAvailable()
  } catch {
    return false
  }
}

function childOutcome(child: ChildProcess): Promise<SubprocessOutcome> {
  const outcome = new Promise<SubprocessOutcome>((resolve, reject) => {
    child.once('error', reject)
    child.once('exit', (exitCode, signal) => { resolve({ exitCode, signal }) })
  })
  void outcome.catch(() => {})
  return outcome
}

function execStdio(spec: SubprocessSpawnSpec): StdioOptions {
  const descriptors = [...runnerStdio(spec, false)]
  while (descriptors.length <= DARWIN_STARTUP_FD) descriptors.push('ignore')
  descriptors[DARWIN_STARTUP_FD] = 'pipe'
  return descriptors
}

/**
 * Launch a private anchor and an exec-in-place direct child of the DSH host.
 * @param spec - Target command, working directory and stream configuration.
 * @param env - Environment passed to the target on exec.
 * @param invocation - Runner executable and arguments shared by the anchor and worker.
 * @returns Target streams, the direct child outcome and an owner that signals and waits for the group.
 */
export function launchDarwinJob(
  spec: SubprocessSpawnSpec,
  env: Record<string, string>,
  invocation: RunnerInvocation = spawnRunnerInvocation(),
): ManagedProcessLaunch {
  const [runner, ...args] = invocation
  const anchor = spawn(runner, args, {
    env: runnerEnvironment(DARWIN_ANCHOR_SELECTION, invocation),
    stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
  })
  const anchorOutcome = childOutcome(anchor)
  let target: ReturnType<typeof spawn>
  try {
    target = spawn(runner, [...args, '--', ...spec.argv], {
      env: runnerEnvironment(DARWIN_EXEC_SELECTION, invocation),
      stdio: execStdio(spec),
    })
  } catch (error) {
    if (anchor.connected) anchor.disconnect()
    throw error
  }
  const targetOutcome = childOutcome(target)
  const startup = target.stdio[DARWIN_STARTUP_FD] as Duplex | undefined
  const handshake = Promise.withResolvers<void>()
  void handshake.promise.catch(() => {})
  const group = anchor.pid
  const snapshot = group === undefined ? undefined : openDarwinGroupSnapshot(group)
  let ready = false
  let committed = false
  let cancelled = false
  let directFinished = false
  let anchorFinished = false
  let forceAt: number | undefined

  function notify(message: 'SIGTERM' | 'SIGKILL' | 'finish'): void {
    if (anchor.connected) anchor.send(message, () => {})
  }

  function failStartup(error: unknown): void {
    if (!cancelled) handshake.reject(error)
    startup?.destroy()
    if (anchor.connected) {
      forceAt ??= Date.now()
      anchor.disconnect()
    }
  }

  if (startup == null) {
    failStartup(new Error('Darwin subprocess startup channel was unavailable'))
  } else {
    const reader = createInterface({ input: startup })
    startup.on('error', failStartup)
    reader.on('line', (line) => {
      try {
        if (line === 'joined' && ready && !committed && !cancelled && anchor.connected) {
          const members = snapshot?.()
          if (group === undefined || members === undefined || !members.includes(group)
            || target.pid === undefined || !members.includes(target.pid)) {
            throw new Error('Darwin subprocess group membership did not match its live anchor')
          }
          committed = true
          startup.write('commit\n')
        } else if (line.startsWith('error ')) {
          failStartup(deserializeRunnerError(JSON.parse(line.slice(6)) as SerializedRunnerError))
        }
      } catch (error) {
        failStartup(error)
      }
    })
    reader.once('close', () => {
      if (committed || cancelled) handshake.resolve()
      else handshake.reject(new Error('Darwin subprocess closed before completing startup'))
    })
    anchor.once('message', (message: unknown) => {
      if (cancelled) return
      if (group === undefined || typeof message !== 'object' || message === null
        || !('anchor' in message) || message.anchor !== group || anchorFinished) {
        failStartup(new Error('invalid Darwin process anchor handshake'))
        return
      }
      ready = true
      const request: DarwinStartup = { pgid: group, cwd: spec.cwd, env }
      startup.write(`${JSON.stringify(request)}\n`)
    })
  }

  void anchorOutcome.then((outcome) => {
    anchorFinished = true
    if (!committed && !cancelled) failStartup(new Error(`Darwin process anchor exited before commit (${outcome.signal ?? outcome.exitCode})`))
  }, (error: unknown) => {
    anchorFinished = true
    failStartup(error)
  })
  void targetOutcome.then(() => { directFinished = true }, () => { directFinished = true })
  const direct = Promise.all([targetOutcome, handshake.promise]).then(([outcome]) => outcome)
  void direct.catch(() => {})

  let range: Promise<void> | undefined
  return {
    stdin: target.stdin,
    stdout: target.stdout,
    stderr: target.stderr,
    control: controlPipe(target, spec.stdio.control),
    direct,
    owner: {
      signal(signal): void {
        if (!committed) {
          cancelled = true
          handshake.resolve()
          // The wrapper has not exec'd and may still be outside the private group.
          // Use only its live ChildProcess handle, never a numeric group signal.
          if (target.exitCode === null && target.signalCode === null) target.kill(signal)
          startup?.destroy()
          if (anchor.connected) anchor.disconnect()
          forceAt ??= Date.now()
          return
        }
        if (signal === 'SIGKILL') forceAt ??= Date.now()
        notify(signal)
      },
      waitForExit(): Promise<void> {
        range ??= (async () => {
          for (;;) {
            const members = snapshot?.() ?? []
            if (directFinished && anchorFinished && members.length === 0) return
            if (directFinished && ready && !anchorFinished && members.length === 1 && members[0] === group) {
              notify('finish')
            }
            if (anchorFinished && forceAt === undefined && members.length > 0) {
              throw new Error('Darwin process group outlived its anchor without a forced shutdown')
            }
            if (forceAt !== undefined && Date.now() - forceAt > FORCE_SETTLEMENT_LIMIT_MS) {
              throw new Error('Darwin process group did not settle after forced termination')
            }
            await delay(20)
          }
        })()
        return range
      },
      terminateForHostExit(): void {
        if (anchor.connected) anchor.disconnect()
      },
    },
  }
}
