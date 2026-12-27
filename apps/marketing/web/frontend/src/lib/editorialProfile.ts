import { useState, useEffect } from 'react'
import { request } from './api'
import type { Readiness, Requirement } from './generationContract'

export type EditorialListing = {
  id: string
  name: string
  version: number
  platform: string
  format: string
  adapter: string
  unavailable?: boolean
  error?: string
  release?: Pick<EditorialProfile, 'version' | 'skills' | 'profileDigest'>
}

export type EditorialDirectory = {
  accountId: string
  platform: string
  bindingGeneration: number
  profiles: EditorialListing[]
  diagnostics: string[]
}

export type EditorialProfile = {
  accountId: string
  method: string
  name: string
  version: number
  activeVersion: number
  profileDigest?: string
  skills: Record<string, string>
  requirements: Requirement[]
  effectiveRequirements: (Requirement & { source: string })[]
  conflicts: string[]
  readiness: Readiness
}

export async function editorialProfile(account: string, method: string) {
  const data = await request<EditorialProfile>('/api/skills-flow/editorial/profile?accountId=' +
    encodeURIComponent(account) + '&method=' + encodeURIComponent(method))
  if (data.accountId !== account || data.method !== method) throw Error('账号或采编技能已变化，请重新载入。')
  return data
}

export function sameRelease(frozen: unknown, profile: NonNullable<EditorialListing['release']>) {
  const pin = frozen as Partial<Pick<EditorialProfile, 'version' | 'skills' | 'profileDigest'>> | undefined
  return pin?.version === profile.version && !!pin.skills &&
    (pin.profileDigest === undefined || pin.profileDigest === profile.profileDigest) &&
    Object.keys(pin.skills).length === Object.keys(profile.skills).length &&
    Object.entries(profile.skills).every(([key, digest]) => pin.skills?.[key] === digest)
}

export function flowProfiles(directory: EditorialDirectory, adapter: string) {
  return directory.profiles.filter(p => p.adapter === adapter && p.platform === directory.platform &&
    p.platform === 'wechat-oa' && p.format === 'article')
}

export function useEditorialDirectory(account: string, platform?: string) {
  const [directory, setDirectory] = useState<EditorialDirectory>()
  const [error, setError] = useState('')
  const [revision, reload] = useState(0)
  useEffect(() => {
    let current = true
    if (!account) return
    request<EditorialDirectory>('/api/skills-flow/editorial/profiles?accountId=' + encodeURIComponent(account))
      .then(data => {
        if (!current) return
        if (data.accountId !== account || (platform && data.platform !== platform)) throw Error('账号或平台已变化，请重新核对。')
        setDirectory(data)
      })
      .catch(e => { if (current) setError(e.message) })
    return () => { current = false }
  }, [account, platform, revision])
  function refresh() {
    setError('')
    setDirectory(undefined)
    reload(n => n + 1)
  }
  return { directory: directory?.accountId === account ? directory : undefined, error, refresh }
}
