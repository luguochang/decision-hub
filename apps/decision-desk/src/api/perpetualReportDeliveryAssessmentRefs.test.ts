// Post-authentication presentation controls derived from the original complete
// synthetic-native wire; these do not authenticate model-assumption bodies.
import { webcrypto } from 'node:crypto'
import { expect, it } from 'vitest'
import nativeComplete from '../product/__fixtures__/saved-report-delivery-native-complete.json'
import { reportParts } from './perpetualSavedReportDelivery.test-support'
import { decisionBodyHash as hash } from './decisionOriginals'
import { checkReportDelivery, deliveryBindingSchema, savedFindingsSchema } from './perpetualReportDelivery'

Object.defineProperty(globalThis, 'crypto', { value: webcrypto, configurable: true })
const mismatch = 'perpetual_report_delivery_original_mismatch'
const condition = { ref: 'decision_model_assumption_synthetic_condition', hash: '1'.repeat(64) }
const foreign = { ref: 'decision_model_assumption_unbound', hash: '2'.repeat(64) }
type Parts = ReturnType<typeof reportParts>

function parts() { return reportParts(structuredClone(nativeComplete)) }
function primary(value: Parts) {
  return value.packet.synthesis.schema_version === 'research-decision-synthesis.v3'
    ? value.packet.synthesis.primary_v2 : value.packet.synthesis
}
function refs(value: Parts) {
  const synthesis = primary(value), candidate = synthesis.candidate_set.candidates[2]
  candidate.condition_refs = [condition]
  return { direction: synthesis.market_distribution.direction_distribution.source_ref,
    condition, exit: candidate.exit_ref, basis: candidate.basis_refs[0] }
}
async function check(value: Parts) {
  const { packet, source } = value, delivery = packet.binding.report_delivery
  packet.review_findings = savedFindingsSchema.parse(packet.review_findings)
  const binding = { ...packet.binding, schema_version: 'perpetual-report-binding.v1' }
  delete binding.report_delivery
  for (const [key, body] of Object.entries({ synthesis: packet.synthesis, review_request: packet.review_request,
    authorization: packet.authorization, findings: packet.review_findings,
    catalog: packet.review_originals, source_binding: binding })) delivery.input_hashes[key] = await hash(body)
  source.report_delivery = delivery
  source.candidate.research_complete = delivery.status === 'complete'
  packet.binding = deliveryBindingSchema.parse(packet.binding)
  return checkReportDelivery(value.wire, packet, source)
}

it('preserves complete catalog-only delivery with both permissions false', async () => {
  const value = parts()
  await expect(check(value)).resolves.toBeUndefined()
  expect(value.source.report_delivery.financial_qualified).toBe(false)
  expect(value.source.report_delivery.execution_authorized).toBe(false)
})

it.each(['v2', 'v3'])('accepts probability-only exact primary direction source in %s', async version => {
  const value = parts(), original = value.packet.synthesis, { direction } = refs(value)
  if (version === 'v3') value.packet.synthesis = { schema_version: 'research-decision-synthesis.v3', primary_v2: original }
  value.packet.review_findings.report_assessment.probability_completeness.evidence_refs = [direction]
  await expect(check(value)).resolves.toBeUndefined()
})

it.each(['condition', 'exit', 'basis'] as const)('accepts cost check exact hold-candidate %s reference', async kind => {
  const value = parts(), reference = refs(value)[kind]
  value.packet.review_findings.report_assessment.cost_protection_and_conditions.evidence_refs = [reference]
  await expect(check(value)).resolves.toBeUndefined()
})

it.each([
  ['cost_protection_and_conditions', 'direction'],
  ['probability_completeness', 'exit'],
  ['frozen_information', 'direction'],
  ['frozen_information', 'condition'],
  ['evidence_balance', 'direction'],
  ['evidence_balance', 'basis'],
] as const)('rejects %s claiming model reference for another purpose: %s', async (name, kind) => {
  const value = parts(), reference = refs(value)[kind]
  value.packet.review_findings.report_assessment[name].evidence_refs = [reference]
  await expect(check(value)).rejects.toThrow(mismatch)
})

it.each(['probability_completeness', 'cost_protection_and_conditions'])('rejects %s unbound model reference', async name => {
  const value = parts()
  value.packet.review_findings.report_assessment[name].evidence_refs = [foreign]
  await expect(check(value)).rejects.toThrow(mismatch)
})

it('rejects direction reference with the right locator but a different hash', async () => {
  const value = parts(), { direction } = refs(value)
  value.packet.review_findings.report_assessment.probability_completeness.evidence_refs = [{ ...direction, hash: foreign.hash }]
  await expect(check(value)).rejects.toThrow(mismatch)
})

it('does not use a V3 outer reference instead of the exact primary direction source', async () => {
  const value = parts(), original = value.packet.synthesis
  value.packet.synthesis = { schema_version: 'research-decision-synthesis.v3', primary_v2: original,
    market_distribution: { direction_distribution: { source_ref: foreign } } }
  value.packet.review_findings.report_assessment.probability_completeness.evidence_refs = [foreign]
  await expect(check(value)).rejects.toThrow(mismatch)
})

it('accepts incomplete needs_revision without upgrading the original cost result', async () => {
  const value = parts(), { direction, exit } = refs(value)
  value.packet.authorization.verdict = 'needs_revision'
  value.packet.binding.report_delivery.status = 'incomplete'
  value.packet.binding.report_delivery.reasons = ['cost_protection_and_conditions_incomplete']
  value.packet.review_findings.report_assessment.probability_completeness.evidence_refs = [direction]
  value.packet.review_findings.report_assessment.cost_protection_and_conditions = {
    ...value.packet.review_findings.report_assessment.cost_protection_and_conditions,
    status: 'incomplete', evidence_refs: [exit] }
  await expect(check(value)).resolves.toBeUndefined()
  expect(value.packet.authorization.verdict).toBe('needs_revision')
  expect(value.source.candidate.research_complete).toBe(false)
})

it('does not count model references as the three key originals or the counter original', async () => {
  const value = parts(), { direction, exit } = refs(value)
  value.packet.review_findings.report_assessment.probability_completeness.evidence_refs = [direction]
  value.packet.review_findings.report_assessment.cost_protection_and_conditions.evidence_refs = [exit]
  value.packet.binding.report_delivery.key_evidence_refs = [direction, exit, condition]
  value.packet.binding.report_delivery.counter_evidence_refs = [direction]
  await expect(check(value)).rejects.toThrow(mismatch)
})

it('keeps distinct content-original counting despite legitimate model assessment references', async () => {
  const value = parts(), { direction } = refs(value)
  value.packet.review_findings.report_assessment.probability_completeness.evidence_refs = [direction]
  const one = value.packet.binding.report_delivery.key_evidence_refs[0]
  value.packet.binding.report_delivery.key_evidence_refs = [one, one, one]
  await expect(check(value)).rejects.toThrow(mismatch)
})
