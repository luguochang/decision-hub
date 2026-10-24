import { readFileSync, writeFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { buildPerpetualReviewerPrompt, canonicalJson, validatePerpetualReviewOriginals } from '../src/perpetual-synthesis-protocol.js'

it('retains the complete additional catalog and review above the old local event cap', () => {
  const root = new URL('../../../../artifacts/d2-event-scenario-action-plans/', import.meta.url)
  const proof = JSON.parse(readFileSync(new URL('native-event-ts-proof.json', root), 'utf8'))
  const originals = JSON.parse(readFileSync(new URL('task2-capacity/capacity-catalog.json', root), 'utf8'))
  const value = validatePerpetualReviewOriginals(proof.prepared.candidate, originals)
  const prompt = buildPerpetualReviewerPrompt(proof.prepared.review_request, '', proof.prepared.preparation.requested_at, value, proof.prepared.preparation.assumptions)
  expect(Buffer.byteLength(canonicalJson(value), 'utf8')).toBeGreaterThan(524288)
  expect(Buffer.byteLength(prompt, 'utf8')).toBeGreaterThan(524288)
  expect(Buffer.byteLength(prompt, 'utf8')).toBeLessThan(800000)
  expect(prompt).toContain(canonicalJson(value))
  expect(prompt).toContain('x'.repeat(180000))
  expect(() => buildPerpetualReviewerPrompt(proof.prepared.review_request, 'x'.repeat(800000), proof.prepared.preparation.requested_at, value)).toThrow('decision_hub_perpetual_review_input_oversized')
  writeFileSync(new URL('task2-capacity/actual-size.json', root), JSON.stringify({catalog_utf8: Buffer.byteLength(canonicalJson(value), 'utf8'), prompt_utf8: Buffer.byteLength(prompt, 'utf8'), prompt_characters: [...prompt].length, model_invoked: false}, null, 2))
})
