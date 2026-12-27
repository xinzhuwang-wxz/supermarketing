import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { checkPlan, prepareTrial } from '../../web/frontend/src/components/trialMaterials.ts'

const setup = {
  key: '折纸', group: '入门', standard: '第一版', start: '2026-11-22T08:00', end: '2026-11-23T08:00',
  repeats: '2', model: '课堂', conditions: '同材料', rubric: '步骤准确', calibration: '校准', floor: '70',
  timeMax: '12', timeGain: '1', feeMax: '5.30', feeGain: '0.10',
}
const sample = (task, adopted) => ({
  work: { task, cohort: '图文', brief: '指南', material: '纸张\n与剪刀 ', draft: '原稿', candidate: '候选' },
  rounds: [adopted, 'yes'].map(adopt => ({ pass: 'yes', adopt, minutes: '6', cost: '1.25', fact: '0', rights: '0' })),
})
const hash = text => createHash('sha256').update(text).digest('hex')
test('keep per-round denominators, money in fen, normalized material bytes and paired allocation', async () => {
  for (const source of ['synthetic', 'measured']) {
    const trial = await prepareTrial(setup, [sample('任务甲', 'yes'), sample('任务乙', 'no')], source)
    for (const file of [trial.contract, trial.allocation, trial.baselineScores, trial.packets]) {
      assert.equal(file.sha256, hash(file.text))
    }
    const contract = JSON.parse(trial.contract.text)
    const group = contract.groups['入门']
    assert.equal(contract.origin, source)
    assert.equal(group.units, 2)
    assert.equal(group.first_pass_floor, 0.7)
    assert.equal(group.thresholds.minutes_per_adopted.baseline_mean, 9)
    assert.equal(group.thresholds.fen_per_adopted.baseline_mean, 187.5)
    assert.equal(group.thresholds.fen_per_adopted.minimum_improvement, 10)
    const scores = JSON.parse(trial.baselineScores.text)
    assert.equal(scores.length, 4)
    assert.equal(scores[0][source === 'synthetic' ? 'cost_synthetic_fen' : 'cost_fen'], 125)
    assert.equal(scores[0][source === 'synthetic' ? 'cost_fen' : 'cost_synthetic_fen'], undefined)
    const tasks = JSON.parse(trial.allocation.text)
    assert.equal(tasks[0].scope, 'calibration')
    assert.deepEqual(tasks.slice(1).map(t => t.blind_id), Object.keys(trial.candidateDrafts))
    assert.equal(trial.materialDigests['纸张\n与剪刀'], hash('纸张\n与剪刀'))
  }
})
test('missing evidence, overlapping tasks, empty denominators and impossible limits block freezing', async () => {
  const one = sample('任务甲', 'yes')
  for (const samples of [[sample('校准', 'yes')], [one, one], [sample('任务甲', 'no')], [{ ...one, rounds: [] }]]) {
    await assert.rejects(prepareTrial(setup, samples, 'synthetic'))
  }
  for (const overrides of [{ end: setup.start }, { repeats: '21' }, { feeMax: '1' }, { feeGain: '0' }]) {
    assert.ok(checkPlan({ ...setup, ...overrides }, [one]).issues.length)
  }
  one.rounds[1].cost = ''
  assert.equal(checkPlan(setup, [one]).issues[0].field, 'cost1')
})
