import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readTrialDraft, saveTrialDraft, clearTrialDraft, trialKey } from '../../web/frontend/src/components/trialDraft.ts'

function fixture() {
  const records = new Map()
  globalThis.location = { pathname: '/' }
  globalThis.window = new EventTarget()
  globalThis.sessionStorage = {
    getItem: k => records.get(k), setItem: (k, v) => records.set(k, v), removeItem: k => records.delete(k),
  }
  const draft = { form: { key: '课堂标题' }, samples: [{ work: { task: '折纸' }, rounds: [{}] }],
    index: 0, step: 1, classification: 'synthetic' }
  return { records, draft }
}
test('only the same account, generation, report, proposal and versions can restore or clear a trial', () => {
  const { draft, records } = fixture()
  const scope = ['a', 2, 'report', 'proposal', 'work', 1, false]
  const key = trialKey(...scope)
  assert.equal(saveTrialDraft(key, draft), true)
  assert.deepEqual(readTrialDraft(key).draft, draft)
  for (let i = 0; i < scope.length; i++) {
    const changed = trialKey(...scope.with(i, String(scope[i]) + 'x'))
    assert.equal(readTrialDraft(changed), undefined)
    records.set(changed, records.get(key))
    assert.equal(readTrialDraft(changed), undefined)
  }
  assert.equal(clearTrialDraft(key, { ...draft, step: 2 }), false)
  assert.equal(clearTrialDraft(key, draft), true)
  assert.equal(readTrialDraft(key), undefined)
})
test('quota errors, sensitive text and upload fields cannot leave obsolete trial copies', () => {
  const { draft, records } = fixture()
  const key = trialKey('a', 1, 'r', 'p', 'w', 1, false)
  assert.equal(saveTrialDraft(key, draft), true)
  draft.form.conditions = '密码：示例'
  assert.equal(saveTrialDraft(key, draft), false)
  assert.equal(records.size, 0)
  assert.equal(readTrialDraft(key).temporary, true)
  assert.ok(clearTrialDraft(key))
  draft.form.conditions = '共用任务'
  assert.equal(saveTrialDraft(key, draft), true)
  sessionStorage.setItem = () => { throw Error('quota') }
  draft.form.key = '更新'
  assert.equal(saveTrialDraft(key, draft), false)
  assert.equal(records.size, 0)
  assert.deepEqual(readTrialDraft(key).draft, draft)
  assert.ok(clearTrialDraft(key))
  assert.equal(saveTrialDraft(key, { ...draft, files: [] }), false)
  assert.equal(readTrialDraft(key), undefined)
})
