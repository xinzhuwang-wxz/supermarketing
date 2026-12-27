export type CreativeDestination = {
  campaign: string
  targetWork?: string
  targetVersion?: string
  targetRun?: string
}

type WorkRef = {
  workId: string
  accountId: string
  runs: { runId: string; state: string }[]
  versions: { versionId: string; runId?: string }[]
}

// Different runs in one campaign may belong to distinct work, even for the same account.
export function creativeDestinationKey({ campaign, targetWork, targetVersion, targetRun }: CreativeDestination) {
  return JSON.stringify([campaign, targetWork, targetVersion, targetRun])
}

export function resolveCreativeWork<T extends WorkRef>(
  works: T[], account: string | null, { targetWork, targetVersion, targetRun }: CreativeDestination,
) {
  if (!targetWork) return { work: works.find(w => w.accountId === account) ?? works[0] }
  const work = works.find(w => w.workId === targetWork && w.accountId === account)
  if (!work) return { error: '当前账号未找到指定工作，请核对原任务和账号。' }
  if (targetVersion && !work.versions.some(v => v.versionId === targetVersion)) {
    return { error: '此工作没有指定版本，请核对原审稿记录。' }
  }
  if (targetRun && !work.runs.some(r => r.runId === targetRun && r.state === 'completed')) {
    return { error: '此工作没有对应的已完成执行记录，请返回原工作核对。' }
  }
  const existing = targetRun && work.versions.find(v => v.runId === targetRun)
  return { work, versionId: targetVersion ?? (existing ? existing.versionId : undefined) }
}
