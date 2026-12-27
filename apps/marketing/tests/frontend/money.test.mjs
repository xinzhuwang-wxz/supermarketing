import { test } from 'node:test'
import assert from 'node:assert/strict'
import { formatFen, formatMeanFen, parseYuan, savedYuan, yuanText } from '../../web/frontend/src/lib/money.ts'

test('yuan decimal input preserves exact integer fen, including precision traps', () => {
  for (const [text, expected] of [
    ['0',0], ['0.00',0], ['0.01',1], ['0.29',29], ['2.55',255], ['01.1',110],
    ['30',3000], ['18.09',1809], ['90071992547409.91',Number.MAX_SAFE_INTEGER],
  ]) assert.equal(parseYuan(text),expected)
  for (const amount of [0,1,9,10,11,29,99,100,137,199,10001,1e15,Number.MAX_SAFE_INTEGER]) {
    assert.equal(parseYuan(yuanText(amount)),amount)
  }
})

test('required blank, malformed, excess decimals and overflow never become zero or rounded fees', () => {
  for (const text of ['', ' ', '1 ', ' 1', '.', '.5', '1.', '1.000', '1.009', '-1', '-0', '+1',
    '1e2', 'Infinity', 'NaN', '¥1.00', '1,000', '0x11', '90071992547409.92', '9'.repeat(350)]) {
    assert.equal(parseYuan(text),null,text)
  }
  for (const limit of [1e9,1e10,1e12,1e15]) {
    assert.equal(parseYuan(yuanText(limit),limit),limit)
    assert.equal(parseYuan(yuanText(limit+1),limit),null)
  }
})

test('legacy brief and review drafts keep their integer fen unit through editing and replay', () => {
  for (const raw of ['0','1','29','1800','3000','10000000000']) {
    const field = savedYuan(raw)
    assert.equal(String(parseYuan(field)),raw)
    assert.equal(formatFen(Number(raw)),'¥'+field)
  }
  for (const raw of [undefined,'',' ', '1e2', '-1', '0.29','9007199254740992']) assert.equal(savedYuan(raw),'')
  assert.equal(savedYuan('1800'),'18.00')
  assert.equal(yuanText(null),'')
  assert.equal(formatFen(null),'待核对')
  assert.equal(formatFen(0),'¥0.00')
  assert.equal(formatFen(1.5),'待核对')
  assert.equal(formatMeanFen(.5),'约 ¥0.0050')
  assert.equal(formatMeanFen(.001),'低于 ¥0.0001')
})
