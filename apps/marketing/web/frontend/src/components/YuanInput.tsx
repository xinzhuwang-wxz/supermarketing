import type { ComponentProps } from 'react'
import { parseYuan, yuanText } from '../lib/money'

type Props = Omit<ComponentProps<'input'>, 'type' | 'step' | 'min' | 'max' | 'ref'> & { maxFen?: number }

export function YuanInput({ maxFen = Number.MAX_SAFE_INTEGER, onInput, ...props }: Props) {
  function validate(input: HTMLInputElement | null) {
    if (!input) return
    input.setCustomValidity(input.value && parseYuan(input.value, maxFen) === null
      ? '请输入 0 至 ' + yuanText(maxFen) + ' 元，最多两位小数。' : '')
  }
  return <input inputMode="decimal" {...props} type="text" ref={validate}
    onInput={event => { validate(event.currentTarget); onInput?.(event) }}/>
}
