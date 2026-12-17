import fs from 'node:fs'
import assert from 'node:assert/strict'
import { independentReviewReceiptV2Schema } from '../../packages/contracts_ts/src/index.ts'

const cases = JSON.parse(fs.readFileSync(new URL('../fixtures/independent_review_cases.json', import.meta.url), 'utf8'))
for (const item of cases) {
  const result = independentReviewReceiptV2Schema.safeParse(item.payload)
  assert.equal(result.success, item.valid, item.name)
  if (result.success) assert.deepEqual(result.data, item.payload, item.name)
}
console.log(JSON.stringify({ cases: cases.length, passed: cases.length, financial_qualified: false }))
