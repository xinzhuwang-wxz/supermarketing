import { useState } from 'react'
import { deviceZone, resolveWall, wallTime } from './zonedDeadline'

const common = ['Asia/Shanghai', 'Asia/Tokyo', 'Europe/London', 'America/New_York', 'America/Los_Angeles', 'UTC']
const names:Record<string,string> = {
  'Asia/Shanghai':'北京时间', 'Asia/Tokyo':'东京时间', 'Europe/London':'伦敦时间',
  'America/New_York':'纽约时间', 'America/Los_Angeles':'洛杉矶时间', UTC:'协调世界时（UTC）',
}
const zones = [...new Set([...common, ...Intl.supportedValuesOf('timeZone')])]

export function ZoneChoice({ value, change, disabled, label = '排期时区' }: {
  value: string
  change: (zone: string) => void
  disabled: boolean
  label?: string
}) {
  return <label style={{ minWidth: 0, maxWidth: '100%' }}>{label}
    <select aria-label={label} className="sm-field" style={{ maxWidth: '100%' }} value={value} disabled={disabled}
      onChange={event => change(event.target.value)}>
      {!zones.includes(value) && <option>{value}</option>}
      {zones.map(zone => <option value={zone} key={zone}>{names[zone] || zone}</option>)}
    </select>
  </label>
}

export function InstantInput({ zone, label, value, change, name }: {
  zone: string
  label: string
  value: string
  change: (iso: string) => void
  name?: string
}) {
  const [invalid, setInvalid] = useState('')
  const warning = !value && invalid
  return <label>{label}
    <input className="sm-field" type="datetime-local" step="1" required name={name}
      value={warning || wallTime(value, zone)} onChange={(event) => {
        const wall = event.target.value
        const instant = resolveWall(wall, zone)
        setInvalid(instant ? '' : wall)
        change(instant)
      }}/>
    {warning && <span role="alert">当地时间不存在或重复，请避开夏令时切换。</span>}
  </label>
}

export function BriefDeadline({ original, draft, draftZone }: { original?: string; draft?: string; draftZone?: string }) {
  const [zone, setZone] = useState(draftZone || deviceZone)
  const [instant, setInstant] = useState(() => original || resolveWall(draft || '', zone))
  return <>
    <InstantInput label="截止时间" name="deadline" zone={zone} value={instant} change={setInstant}/>
    <ZoneChoice value={zone} change={setZone} label="截止时区" disabled={false}/>
    <input type="hidden" name="deadlineZone" value={zone}/>
    <input type="hidden" name="deadlineInstant" value={instant}/>
    {instant && <small>切换时区保留同一时刻 · UTC {wallTime(instant, 'UTC').replace('T', ' ')}</small>}
  </>
}
