/** One label for an operating account wherever the operator has to choose a destination. */
import { PLATFORMS } from '../lib/publicationPlatforms'
import { accountLabel, accountPrefix } from './workspaceNavigation'

type Account = { accountId: string; displayName: string; platform: string }

const platformNames = new Map(PLATFORMS.map(({ key,label }) => [key,label]))

export function accountChoices<T extends Account>(accounts: readonly T[]) {
  const labels = accounts.map(row => accountLabel(row.displayName, platformNames.get(row.platform) ?? row.platform))
  const counts = new Map<string,number>()
  for (const label of labels) counts.set(label,(counts.get(label) ?? 0) + 1)
  return accounts.map((account,index) => ({
    account,
    label: counts.get(labels[index]) === 1 ? labels[index]
      : labels[index] + ' · ' + accountPrefix(accounts,account.accountId),
  }))
}
