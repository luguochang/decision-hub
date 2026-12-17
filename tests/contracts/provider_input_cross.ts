import fs from 'node:fs'
import * as generated from '../../packages/contracts_ts/src/generated/r2.ts'
import * as publicContracts from '../../packages/contracts_ts/src/index.ts'

// Actual generated Zod codecs; synthetic shapes confer no producer authority.
const cases = JSON.parse(fs.readFileSync(new URL('../fixtures/provider_input_cases.json', import.meta.url), 'utf8'))
for (const sample of cases) {
  const parts = sample.definition.split('_')
  const name = parts[0] + parts.slice(1).map((part: string) => part[0].toUpperCase() + part.slice(1)).join('') + 'Schema'
  const schema = generated[name as keyof typeof generated]
  if (!schema || typeof schema !== 'object' || !('safeParse' in schema)) {
    throw new Error(`Missing generated provider codec ${name}`)
  }
  if (publicContracts[name as keyof typeof publicContracts] !== schema) {
    throw new Error(`Public provider codec differs from generated ${name}`)
  }
  const accepted = schema.safeParse(sample.value).success
  if (accepted !== sample.expected) throw new Error(`${sample.name}: accepted=${accepted}`)
}
console.log(JSON.stringify({ cases: cases.length, matched: true, scope: 'canonical wire shape only; no authenticated producer or financial qualification' }))
