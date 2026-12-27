import { parseYuan } from '../lib/money.ts'

const fee = (s: string) => parseYuan(s || '', 1e10)
export type Fields = Record<string, string>
export type Sample = {
  work: Fields
  rounds: Fields[]
}
export type Issue = {
  step: number
  field: string
  message: string
  index?: number
}
export const blankSample = (): Sample => ({ work: {}, rounds: [] })
export const roundsFor = (f: Fields) => {
  const n = Number(f.repeats)
  return Number.isInteger(n) && n >= 1 && n <= 20 ? n : 0
}
const calibrations = (f: Fields) => (f.calibration || '').split('\n').map(line => line.trim()).filter(Boolean)
const valid = (s: string, max: number, integer = false) =>
  !!s?.trim() && Number(s) >= 0 && Number(s) <= max && (!integer || Number.isInteger(Number(s)))

function amount(f: Fields, key: string, suffix: string) {
  const s = f[key + suffix]?.trim()
  return s ? key === 'fee' ? fee(s) ?? NaN : Number(s) : NaN
}

export function checkPlan(f: Fields, samples: Sample[]) {
  const issues: Issue[] = []
  const required = (field: string, label: string) => {
    if (!f[field]?.trim()) issues.push({ step: 0, field, message: '请填写' + label })
  }
  required('key', '试验名称')
  required('standard', '标准版本')
  required('group', '适用分组')
  required('model', '模型版本')
  required('conditions', '共用条件')
  required('rubric', '评价标准')
  if (!Number.isFinite(Date.parse(f.start))) issues.push({ step: 0, field: 'start', message: '请选择观察开始时间' })
  if (!(Date.parse(f.end) > Date.parse(f.start))) issues.push({ step: 0, field: 'end', message: '结束时间须晚于开始时间' })
  if (!valid(f.floor, 100)) issues.push({ step: 0, field: 'floor', message: '请填写 0 到 100 之间的一稿通过率' })
  const repeats = roundsFor(f)
  if (!repeats) issues.push({ step: 0, field: 'repeats', message: '请填写 1 到 20 之间的整数轮次' })
  const names = calibrations(f)
  const used = new Set(names)
  if (!names.length || used.size !== names.length) {
    issues.push({ step: 0, field: 'calibration', message: '至少填写一项校准任务，名称不能重复' })
  }
  let minutes = 0, cost = 0, complete = true
  const totals = Array.from({ length: repeats }, () => ({ count: 0, minutes: 0, cost: 0 }))
  samples.forEach(({ work, rounds }, index) => {
    const report = (field: string, note: string) => {
      issues.push({ step: 1, field, index, message: '作品 ' + (index + 1) + ' · ' + note })
    }
    const name = work.task?.trim()
    if (!name || used.has(name)) report('task', '请为盲评任务单独命名，勿与校准或其他作品重复')
    used.add(name)
    for (const [field, label] of Object.entries({ cohort: '样本类别', brief: '匿名要求', material: '共用材料',
      draft: '原稿', candidate: '候选稿' })) {
      if (!work[field]?.trim()) report(field, '请填写' + label)
    }
    totals.forEach((sum, i) => {
      const row = rounds[i] || {}
      const bad = (field: string, note: string) => {
        complete = false
        report(field + i, '第 ' + (i + 1) + ' 轮' + note)
      }
      if (!['yes', 'no'].includes(row.pass)) bad('pass', '请选择一稿是否通过')
      if (!['yes', 'no'].includes(row.adopt)) bad('adopt', '请选择审后是否采用')
      if (!valid(row.minutes, 100000)) bad('minutes', '返工应为 0 至 10 万分钟')
      if (fee(row.cost) === null) bad('cost', '费用应为 0 至 1 亿元，最多两位小数')
      if (!valid(row.fact, 10000, true)) bad('fact', '事实错误数应为 0 至 10000 的整数')
      if (!valid(row.rights, 10000, true)) bad('rights', '权利错误数应为 0 至 10000 的整数')
      sum.count += Number(row.adopt === 'yes')
      sum.minutes += Number(row.minutes)
      sum.cost += fee(row.cost) ?? 0
    })
  })
  if (complete) totals.forEach((sum, i) => {
    if (!sum.count) issues.push({ step: 1, field: 'adopt' + i, index: 0,
      message: '第 ' + (i + 1) + ' 轮没有采用件，无法计算单件均值。请补齐样本或重新设计试验' })
    minutes += sum.minutes / sum.count / repeats
    cost += sum.cost / sum.count / repeats
  })
  const ready = complete && repeats > 0 && totals.every(t => t.count)
  for (const [k, label, mean] of [['time', '返工', minutes], ['fee', '费用', cost]] as const) {
    const max = amount(f, k, 'Max')
    const gain = amount(f, k, 'Gain')
    if (!(max >= 0 && Number.isFinite(max)) || (ready && max < mean)) {
      issues.push({ step: 2, field: k + 'Max', message: label + '上限须为非负数，且不低于原方法均值' })
    }
    if (!(gain > 0 && Number.isFinite(gain))) {
      issues.push({ step: 2, field: k + 'Gain', message: '请填写大于零的' + label + '最少改善量' })
    }
  }
  return { issues, ready, minutes, cost, repeats }
}

async function digest(raw: string) {
  if (!crypto.subtle) throw new Error('请使用安全连接打开工作台，再核对材料。')
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw))
  return [...new Uint8Array(bytes)].map(b => b.toString(16).padStart(2, '0')).join('')
}

export async function snapshotText(text: string, label: string) {
  if (new TextEncoder().encode(text).length > 1_000_000) throw new Error(label + '超过 1 MB，请缩小试验规模。')
  return { text, sha256: await digest(text) }
}

export async function prepareTrial(f: Fields, samples: Sample[], classification: string) {
  const { issues, minutes, cost, repeats } = checkPlan(f, samples)
  if (issues.length) throw new Error(issues[0].message)
  if (!samples.length || samples.length > 500) throw new Error('请选用 1 至 500 件独立作品。')
  const bounds = (key: string, baseline_mean: number) => ({
    baseline_mean, upper_limit: amount(f, key, 'Max'), minimum_improvement: amount(f, key, 'Gain'),
  })
  const group = f.group.trim()
  const contract = {
    groups: { [group]: { units: samples.length, first_pass_floor: Number(f.floor) / 100,
      thresholds: { minutes_per_adopted: bounds('time', minutes), fen_per_adopted: bounds('fee', cost) } } },
    origin: classification, repeats, rubric: f.rubric.trim(), window: [f.start, f.end].map(v => new Date(v).toISOString()),
  }
  const held = samples.map(({ work }, i) => ({
    task_id: work.task.trim(), scope: 'holdout', account: group, cohort: work.cohort.trim(), blind_id: 'unit-' + (i + 1),
  }))
  const allocation = [...calibrations(f).map(task_id => ({ task_id, scope: 'calibration' })), ...held]
  const packets = held.map(({ blind_id, scope }, i) => {
    const { brief, material, draft } = samples[i].work
    // The server trims dictionary keys. Hash exactly the material used for lookup and review.
    return { blind_id, scope, brief, material: material.trim(), draft }
  })
  const scores = held.flatMap(({ blind_id }, i) => samples[i].rounds.slice(0, repeats).map((r, n) => ({
    blind_id, repeat: n + 1, first_pass: r.pass === 'yes', adopted_after_review: r.adopt === 'yes',
    edit_minutes: Number(r.minutes), [classification === 'synthetic' ? 'cost_synthetic_fen' : 'cost_fen']: fee(r.cost),
    hard_fact_errors: Number(r.fact), rights_errors: Number(r.rights),
  })))
  if (samples.reduce((size, s) => size + s.work.draft.length + s.work.candidate.length, 0) * repeats > 12_000_000) {
    throw new Error('稿件总量超出本次容量，请减少作品或轮次。')
  }
  const materials = [...new Set(packets.map(p => p.material))]
  return {
    experimentKey: f.key.trim(), standardVersion: f.standard.trim(), group, classification,
    baselineModel: f.model.trim(), candidateModel: f.model.trim(),
    baselineConditions: f.conditions.trim(), candidateConditions: f.conditions.trim(),
    contract: await snapshotText(JSON.stringify(contract), '评价标准'),
    allocation: await snapshotText(JSON.stringify(allocation), '任务分配'),
    packets: await snapshotText(JSON.stringify(packets), '匿名任务材料'),
    baselineScores: await snapshotText(JSON.stringify(scores), '原方法记录'),
    candidateDrafts: Object.fromEntries(held.map(({ blind_id }, i) => [blind_id, samples[i].work.candidate])),
    materialDigests: Object.fromEntries(await Promise.all(materials.map(async m => [m, await digest(m)]))),
  }
}
