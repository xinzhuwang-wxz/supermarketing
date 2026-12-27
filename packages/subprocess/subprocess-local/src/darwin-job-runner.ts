/** Private same-session group anchor and replacing exec worker. */

import { Socket } from 'node:net'
import { createInterface } from 'node:readline'
import { delimiter, isAbsolute, resolve } from 'node:path'
import { getSystemErrorName } from 'node:util'
import { createLazyRequire } from '@deepseek-ai/dsh-lazy-require'
import { SUBPROCESS_CONTROL_ENV, SUBPROCESS_CONTROL_FD } from '@deepseek-ai/dsh-subprocess/control'
import { openDarwinProcessGroup } from './darwin-process-group.ts'
import { serializeRunnerError } from './runner-protocol.ts'

const requireKoffi = createLazyRequire<typeof import('koffi')['default']>('koffi', import.meta.url)
/** Selects the runner that leads the private process group and holds the IPC lease. */
export const DARWIN_ANCHOR_SELECTION = 'darwin-anchor'
/** Selects the worker that joins the group and replaces itself with the target program. */
export const DARWIN_EXEC_SELECTION = 'darwin-exec'
/** Bidirectional startup descriptor that closes on successful exec. */
export const DARWIN_STARTUP_FD = 4

/** Group to join and target execution settings sent by the parent before commit. */
export interface DarwinStartup {
  pgid: number
  cwd: string
  env: Record<string, string>
}

/** Open the IPC lease and signal only the running anchor's own group. */
export function runDarwinAnchor(): void {
  if (process.platform !== 'darwin' || !process.connected || process.send === undefined) {
    throw new Error('Darwin anchor requires a private process lease')
  }
  const system = requireKoffi().load(null)
  if (system.func('int setpgid(int pid, int pgid)')(0, 0) !== 0) {
    throw new Error('could not create the private Darwin subprocess group')
  }
  const group = openDarwinProcessGroup()
  const ignoreTerm = (): void => {}
  const force = (): void => { group.signal('SIGKILL') }
  process.on('SIGTERM', ignoreTerm)
  process.once('disconnect', force)
  process.on('message', (message: unknown) => {
    if (message === 'SIGTERM') group.signal('SIGTERM')
    if (message === 'SIGKILL') force()
    if (message === 'finish' && !group.hasMembers()) {
      process.removeListener('disconnect', force)
      process.disconnect()
    }
  })
  process.send({ anchor: process.pid })
}

function spawnError(program: string, errno: number): Error {
  const code = getSystemErrorName(-errno)
  return Object.assign(new Error(`spawn ${program} ${code}`), { code, syscall: `spawn ${program}`, path: program })
}

function execute(argv: string[], startup: DarwinStartup): never {
  const koffi = requireKoffi()
  const system = koffi.load(null)
  // fcntl is variadic on Darwin arm64 and integer flags use its variadic ABI.
  const fcntl = system.func('int fcntl(int fd, int command, ...)')
  const descriptors = startup.env[SUBPROCESS_CONTROL_ENV] === 'pipe'
    ? [0, 1, 2, SUBPROCESS_CONTROL_FD]
    : [0, 1, 2]
  for (const fd of [...descriptors, DARWIN_STARTUP_FD]) {
    const flags: unknown = fcntl(fd, 1) // F_GETFD
    if (typeof flags !== 'number' || flags === -1 || fcntl(fd, 2, 'int', fd === DARWIN_STARTUP_FD ? flags | 1 : flags & ~1) === -1) {
      throw new Error(`could not configure Darwin subprocess descriptor ${fd}`)
    }
  }
  const program = argv[0] as string
  try {
    process.chdir(startup.cwd)
  } catch (error) {
    throw spawnError(program, Math.abs((error as NodeJS.ErrnoException).errno ?? -2))
  }
  const execve = system.func('int execve(const char *path, const char **argv, const char **env)')
  const env = [...Object.entries(startup.env).map(([key, value]) => `${key}=${value}`), null]
  const candidates = program.includes('/') ? [program] : (startup.env.PATH ?? '/usr/bin:/bin').split(delimiter)
    .map(directory => resolve(isAbsolute(directory) ? directory : resolve(startup.cwd, directory), program))
  let permissionError: Error | undefined
  for (const candidate of candidates) {
    execve(candidate, [...argv, null], env)
    let errno = koffi.errno()
    if (errno === 8) { // ENOEXEC
      execve('/bin/sh', ['/bin/sh', candidate, ...argv.slice(1), null], env)
      errno = koffi.errno()
    }
    if (candidates.length === 1 || (errno !== 2 && errno !== 20 && errno !== 13)) throw spawnError(program, errno)
    if (errno === 13) permissionError ??= spawnError(program, errno)
  }
  throw permissionError ?? spawnError(program, 2)
}

/**
 * Join the live anchor before the parent permits target execution.
 * @param argv - Target program followed by its arguments.
 */
export async function runDarwinExec(argv: string[]): Promise<void> {
  const startup = new Socket({ fd: DARWIN_STARTUP_FD, readable: true, writable: true, allowHalfOpen: true })
  const reader = createInterface({ input: startup })
  try {
    const lines = reader[Symbol.asyncIterator]()
    const request = await lines.next()
    if (request.done === true) return
    const input = JSON.parse(request.value) as DarwinStartup
    const setProcessGroup = requireKoffi().load(null).func('int setpgid(int pid, int pgid)')
    if (!Number.isSafeInteger(input.pgid) || input.pgid <= 0 || setProcessGroup(0, input.pgid) !== 0) {
      throw new Error('could not join the private Darwin subprocess group')
    }
    startup.write('joined\n')
    const commit = await lines.next()
    if (commit.done === true || commit.value !== 'commit') return
    execute(argv, input)
  } catch (error) {
    process.exitCode = 127
    await new Promise<void>((resolveClose) => {
      startup.end(`error ${JSON.stringify(serializeRunnerError(error))}\n`, resolveClose)
    })
  } finally {
    reader.close()
    startup.destroy()
  }
}
