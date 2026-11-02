import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { optionalOriginalTextHash, parseCanonicalOptionalOriginal } from '../src/host/python-canonical-optional-original.js'

const oracle = JSON.parse(readFileSync(new URL('./fixtures/python-canonical-optional-oracle.json', import.meta.url), 'utf8')) as {
  float_cases: [string, string][]; object_cases: string[]
}
it('matches exact Python producer tokens and original IEEE64 values across deterministic finite cases', () => {
  const failures: string[] = []
  for (const [raw, bits] of oracle.float_cases) {
    try {
      const value = parseCanonicalOptionalOriginal(raw)
      if (typeof value !== 'number') throw new Error('not_number')
      const buffer = Buffer.alloc(8); buffer.writeDoubleBE(value)
      if (buffer.toString('hex') !== bits) throw new Error('changed_bits')
    } catch { failures.push(raw) }
  }
  expect(failures.slice(0, 12), `${failures.length} mismatches`).toEqual([])
})
it.each(oracle.object_cases)('accepts exact Python strings/key order and mixed numeric data: %s', raw => {
  expect(parseCanonicalOptionalOriginal(raw)).toEqual(JSON.parse(raw))
})
it.each([' 1', '1 ', '1.00', '1e0', '1E+16', '1e16', '1e-5', '0.00001', '-0', 'NaN', 'Infinity', '1e+309', '{"b":0,"a":1}', '{"a":0,"a":1}', '{"a": 1}', '[1,]', '"\\u4e2d"', '"\\ud800"', '9007199254740993'])('rejects noncanonical/unsafe or ambiguous raw token: %s', raw => {
  expect(() => parseCanonicalOptionalOriginal(raw)).toThrow()
})
it('retains controlled optional body raw bytes and hashes', () => {
  const catalog = {originals:JSON.parse(readFileSync(new URL('./fixtures/python-canonical-optional-rows.json', import.meta.url), 'utf8'))}
  for (const row of catalog.originals.filter((row: any) => ['positioning_conditional', 'macro_liquidity_context'].includes(row.role))) {
    const before = row.body_json
    expect(parseCanonicalOptionalOriginal(before)).toEqual(JSON.parse(before))
    expect(optionalOriginalTextHash(before)).toBe(row.source_ref.hash)
    expect(row.body_json).toBe(before)
  }
})

it.each(['9007199254740993','-9007199254740993','1'+'0'.repeat(310)])('explicitly fails closed on Python-valid unsupported integer tokens: %s',raw=>{
 expect(()=>parseCanonicalOptionalOriginal(raw)).toThrow('decision_hub_optional_original_integer_unsupported')
})
it('keeps prototype keys as data and accepts Python codepoint rather than UTF16 ordering',()=>{
 const data=parseCanonicalOptionalOriginal('{"__proto__":{"polluted":true},"safe":1}') as any
 expect(Object.getPrototypeOf(data)).toBe(Object.prototype);expect(Object.prototype).not.toHaveProperty('polluted')
 expect(Object.hasOwn(data,'__proto__')).toBe(true)
})


it('explicitly narrows the former opaque-body acceptance of a native-roundtrippable unsafe integer',()=>{
 const raw='9007199254740992';expect(JSON.stringify(JSON.parse(raw))).toBe(raw)
 expect(()=>parseCanonicalOptionalOriginal(raw)).toThrow('decision_hub_optional_original_integer_unsupported')
})
