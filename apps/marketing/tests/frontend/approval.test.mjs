import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { runInNewContext } from 'node:vm'
import { test } from 'node:test'

const require = createRequire(new URL('../../web/frontend/package.json', import.meta.url))
const ts = require('typescript')
function load(path, imports = {}) {
  const file = new URL('../../web/frontend/src/lib/' + path + '.ts', import.meta.url)
  const exports = {}
  const config = { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
  const code = ts.transpileModule(readFileSync(file, 'utf8'), { compilerOptions: config })
  runInNewContext(code.outputText, { exports, require: name => imports[name] })
  return exports
}
const contract = load('generationContract')
const { approvalStep, imageTasks } = load('approval', { './generationContract': contract })
const checks = Array.from({ length: 7 }, (_, i) => ({ id: 'r' + i, kind: i < 5 ? 'review' : 'length',
  status: 'review', mode: i < 5 ? 'hard' : 'reference' }))
const report = { digest: 'sample', status: 'review', checks }
const result = { generationContract: {}, generationReport: report }
const progress = contract.reviewDraft(report, '', '', {})
const step = data => approvalStep({ result, progress, ...data })

test('approval guide counts decisions and deviations once and locates the first actual gap', () => {
  assert.match(step().reason, /5 项独立审校、2 项参考差异/)
  assert.match(step().target, /actor/)
  const partial = contract.reviewDraft(report, '审稿人', '', {}, { r0: '已核现场告示' }, { r0: 'pass' })
  assert.match(step({ progress: partial }).reason, /4 项独立审校、2 项参考差异/)
  assert.match(step({ progress: partial }).target, /choice-1/)
  assert.equal(step({ passed: true }), undefined)
})

test('stale, unavailable, unknown, retargeted and returned versions never route to an ordinary submission', () => {
  assert.match(step({ dirty: true }).reason, /尚未保存/)
  assert.match(step({ hold: true, pending: true }).reason, /查回/)
  assert.match(step({ targetChanged: true, bindingChanged: true }).reason, /重新绑定/)
  assert.match(step({ needsRecheck: true }).target, /recheck/)
  assert.match(step({ result: { ...result, generationUnavailable: true } }).reason, /经营账号/)
  const returned = { ...result, generationReport: { ...report, reviewState: 'rework' } }
  assert.match(step({ result: returned }).target, /data-returned/)
})

test('a current image issue opens the correct field, an older result only routes to media', () => {
  const row = { kind: 'placements', status: 'blocked' }
  const blocked = { ...result, generationReport: { ...report, checks: [row] } }
  assert.match(step({ result: blocked }).target, /ms-media/)
  row.imageIssues = [{ number: 2, fields: ['source', 'caption', 'license'] }]
  assert.match(step({ result: blocked }).target, /number="2".*source/)
  assert.match(imageTasks(row)[2].target, /number="2".*license/)
})

const { directlyReviewed } = load('approval', { './generationContract': contract })
const { preferredVersion, draftFrom } = load('manuscripts', {
  './approval': { directlyReviewed }, './manuscriptFocus': load('manuscriptFocus'), './generationContract': contract,
})

test('only an explicit current server decision covers independent review, never blocks or rework', () => {
  assert.equal(directlyReviewed(result), false)
  const direct = { ...result, directConfirmation: true }
  assert.equal(directlyReviewed(direct), true)
  assert.equal(directlyReviewed({ ...direct, directConfirmation: 'true' }), false)
  assert.equal(directlyReviewed({ ...direct, generationUnavailable: true }), false)
  for (const row of [null, { ...report, reviewState: 'rework' }, { ...report, checks: [{ ...checks[0], verdict: 'rework' }] },
    { ...report, contractDigest: 'old' }, { ...report, checks: [{ ...checks[0], status: 'blocked' }] }]) {
    assert.equal(directlyReviewed({ ...direct, generationReport: row }), false)
  }
})

test('a bound account article wins over a later unassigned copy without overriding explicit choices', () => {
  const account = { accountId: 'mine', bindingGeneration: 2 }
  const mine = { id: 'a', revision: 4, accountId: 'mine', platform: 'wechat-oa', format: 'article',
    publishTargetChosen: true, publishTargetGeneration: 2, directConfirmation: true }
  const free = { ...mine, id: 'b', revision: 1, accountId: '', publishTargetChosen: false }
  const other = { ...mine, id: 'c', accountId: 'someone' }
  const rows = [mine, free, other]
  assert.equal(preferredVersion(rows, undefined, account), mine)
  assert.equal(preferredVersion(rows, 'b', account), free)
  for (const id of ['c', 'new', 'missing']) assert.equal(preferredVersion(rows, id, account), undefined)
  assert.equal(preferredVersion(rows), free)
  assert.equal('directConfirmation' in draftFrom({}, 'wechat-oa', mine), false)
})

test('save advice follows the new decision, account, delivery target and any return', () => {
  const { savedAdvice } = load('approval', { './generationContract': contract })
  const next = overrides => savedAdvice({ direct: true, store: true, status: 'review', ...overrides })
  assert.equal(next(), '可确认定稿')
  assert.match(next({ targetNeeded: true }), /选择发布目标/)
  assert.match(next({ targetNeeded: true, reconfirm: true }), /核对发布目标/)
  assert.match(next({ store: false }), /仅确认审核/)
  assert.match(next({ direct: false }), /本版审校/)
  assert.match(next({ returned: true }), /返工/)
  for (const state of [{ blocked: true }, { status: 'blocked' }, { status: 'unavailable' }, { direct: false, status: 'stale' }]) {
    assert.doesNotMatch(next(state), /可确认定稿/)
  }
})

test('a later binding of a duplicate without summary does not supersede the reviewed article', () => {
  const account = { accountId: 'mine', platform: 'wechat-oa', bindingGeneration: 2 }
  const edited = { ...result, id: 'original', revision: 4, platform: account.platform, format: 'article', accountId: 'mine',
    publishTargetChosen: true, publishTargetGeneration: 2, directConfirmation: true, status: 'draft',
    title: '展览', body: '导览安排', summary: '手工摘要' }
  const copy = { ...edited, id: 'later', revision: 2, summary: '  ', directConfirmation: false }
  const rows = [edited, copy]
  assert.equal(preferredVersion(rows, undefined, account), edited)
  const final = { ...edited, revision: 5, status: 'reviewed' }
  assert.equal(preferredVersion([final, copy], undefined, account), final)
  assert.equal(preferredVersion([final, copy], copy.id, account), copy)
  const passed = { ...final, directConfirmation: false, generationReport: { digest: 'd', status: 'passed', checks: [] } }
  assert.equal(preferredVersion([passed, copy], undefined, account), passed)
  assert.equal(preferredVersion([final, { ...copy, body: '新改稿' }], undefined, account).id, copy.id)
  assert.equal(preferredVersion(rows, copy.id, account), copy)
  assert.equal(preferredVersion(rows, 'new', account), undefined)
  for (const field of [{ body: '导览调整' }, { title: '新展览' }, { summary: '另写的摘要' }]) {
    const changed = { ...copy, ...field }
    assert.equal(preferredVersion([edited, changed], undefined, account), changed)
  }
  for (const invalid of [{ directConfirmation: false }, { generationNeedsRevision: true }, { editorialGeneration: 1 },
    { generationReport: { ...report, reviewState: 'rework' } }]) {
    assert.equal(preferredVersion([{ ...edited, ...invalid }, copy], undefined, account), copy)
  }
})

test('a trusted source can lead to a same-platform target only while entirely ownerless', () => {
  const { reviewedBeforeBinding } = load('approval', { './generationContract': contract })
  const account = { accountId: 'mine', platform: 'wechat-oa', bindingGeneration: 4 }
  const row = { ...result, directConfirmation: true, platform: 'wechat-oa', format: 'article', status: 'draft', accountId: '' }
  assert.equal(reviewedBeforeBinding({}, row, account), true)
  assert.equal(load('manuscriptFocus').matchesTaskOwner(row, account), false)
  assert.equal(reviewedBeforeBinding({}, row, { ...account, platform: 'zhihu' }), false)
  assert.equal(reviewedBeforeBinding({}, row, account, result), false)
  for (const patch of [{ generationContract: { accountId: 'mine' } }, { generationContract: { bindingGeneration: 1 } },
    { editorialGeneration: 0 }, { creationAccountId: 'other' }, { accountId: 'mine' }, { publishTargetGeneration: 1 },
    { ownerEpoch: 1 }, { generationUnavailable: true }, { generationNeedsRevision: true }, { publishTargetChosen: true }]) {
    assert.equal(reviewedBeforeBinding({}, { ...row, ...patch }, account), false)
  }
  for (const field of ['metadata', 'generationContract', 'creationReceipt']) {
    assert.equal(reviewedBeforeBinding({ [field]: { accountId: 'other' } }, row, account), false)
    assert.equal(reviewedBeforeBinding({ [field]: { bindingGeneration: 3 } }, row, account), false)
  }
})
