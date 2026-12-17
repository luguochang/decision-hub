import { createHash } from 'node:crypto'
import { independentReviewReceiptV2Schema, researchSynthesisCandidateSchema, researchCapabilityResultSchema, type EvidenceCandidate, type ResearchCapabilityResult, type ResearchSessionRequest, type ResearchSynthesisCandidate } from '@decision-hub/contracts-ts'
import { z } from 'zod'
import { deterministicIds } from './host/session-correlation.js'
import type { CancellationBinding } from './host/command-cancellation.js'
import type { ModelAgentLineage, SessionEventLike } from './host/dsh-public.js'

export interface SynthesisReviewContext {
  readonly binding: CancellationBinding
  readonly request: ResearchSessionRequest
  readonly events: readonly SessionEventLike[]
  readonly admittedEvidence: readonly EvidenceCandidate[]
}
export type CurrentSynthesisReviewContextReader = (agent: ModelAgentLineage, signal: AbortSignal) => Promise<SynthesisReviewContext>
export type SynthesisReviewContextReader = (agent: ModelAgentLineage, candidateRequestId: string, signal: AbortSignal) => Promise<SynthesisReviewContext>

// This registry wires the live Host service to a tool plugin. It stores no candidate,
// receipt, attempt or checkpoint; every decision is rebuilt from official durable events.
const readers = new WeakMap<object, { synthesis: SynthesisReviewContextReader; current?: CurrentSynthesisReviewContextReader }>()
export function registerSynthesisReviewContext(root: object, reader: SynthesisReviewContextReader, current?: CurrentSynthesisReviewContextReader): () => void {
  if (readers.has(root)) throw new Error('decision_hub_synthesis_reader_conflict')
  const installed = { synthesis: reader, current }
  readers.set(root, installed)
  return () => { if (readers.get(root) === installed) readers.delete(root) }
}
export async function readSynthesisReviewContext(root: object, agent: ModelAgentLineage, candidateRequestId: string, signal: AbortSignal): Promise<SynthesisReviewContext> {
  const reader = readers.get(root)
  if (!reader) throw new Error('decision_hub_synthesis_reader_unavailable')
  return reader.synthesis(agent, candidateRequestId, signal)
}

type JsonRecord = Record<string, unknown>

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function uniqueStrings(value: unknown): unknown {
  if (!Array.isArray(value)) return value
  if (!value.every(item => typeof item === 'string')) return value
  return [...new Set(value)]
}

function normalizeLinks(value: unknown): unknown {
  if (!Array.isArray(value)) return value
  return value.map((link) => (
    isRecord(link)
      ? { ...link, evidence_refs: uniqueStrings(link.evidence_refs) }
      : link
  ))
}

/**
 * Repair representation-only mistakes before schema validation.
 *
 * This never invents a claim or Evidence ID. It only removes duplicate IDs and
 * fills the causal-case summary list from IDs already cited by the submitted
 * links. The Hub still verifies every resulting ID against the trusted Session.
 */
export function normalizeSynthesisCandidate(value: unknown): unknown {
  if (!isRecord(value)) return value
  const normalized: JsonRecord = { ...value }
  // Some providers occasionally place the horizon array inside causal_case
  // even though the contract makes it a sibling of causal_case. This is a
  // representation-only repair: move the exact array, without changing any
  // horizon object, only when the required top-level field is absent. If both
  // locations are present we leave the payload untouched so the strict schema
  // reports the ambiguity instead of silently choosing one version.
  if (
    value.horizons === undefined
    && isRecord(value.causal_case)
    && Array.isArray(value.causal_case.horizons)
  ) {
    const { horizons, ...causalCase } = value.causal_case
    normalized.horizons = horizons
    normalized.causal_case = causalCase
  }
  if (Array.isArray(normalized.horizons)) {
    normalized.horizons = normalized.horizons.map((horizon) => (
      isRecord(horizon)
        ? { ...horizon, evidence_refs: uniqueStrings(horizon.evidence_refs) }
        : horizon
    ))
  }
  if (!isRecord(normalized.causal_case)) return normalized

  const causalCase: JsonRecord = {
    ...normalized.causal_case,
    main_chain: normalizeLinks(normalized.causal_case.main_chain),
    opposite_chain: normalizeLinks(normalized.causal_case.opposite_chain),
  }
  if (normalized.causal_case.evidence_refs === undefined) {
    const cited: string[] = []
    for (const chainName of ['main_chain', 'opposite_chain']) {
      const chain = causalCase[chainName]
      if (!Array.isArray(chain)) continue
      for (const link of chain) {
        if (!isRecord(link) || !Array.isArray(link.evidence_refs)) continue
        for (const evidenceId of link.evidence_refs) {
          if (typeof evidenceId === 'string') cited.push(evidenceId)
        }
      }
    }
    causalCase.evidence_refs = [...new Set(cited)]
  } else {
    causalCase.evidence_refs = uniqueStrings(normalized.causal_case.evidence_refs)
  }
  normalized.causal_case = causalCase
  return normalized
}

const legacyReceiptSchema = z.object({
  schema_version: z.literal('independent-review-receipt.v1'), role: z.literal('independent_reviewer'),
  target_claim: z.string().min(1), evidence_refs: z.array(z.string().min(1)).min(1), challenge: z.string().min(1),
  resolution: z.enum(['accepted', 'bounded', 'requires_new_evidence', 'rejected']),
  limitations: z.preprocess(value => typeof value === 'string' ? [value] : value, z.array(z.string().min(1))).default([]),
}).strict()
const receiptSchema = z.union([legacyReceiptSchema, independentReviewReceiptV2Schema])
type Receipt = z.infer<typeof receiptSchema>

/** Return safe schema paths only; never quote untrusted review text in errors. */
export function validateFrozenReviewerOutput(output: unknown, version: Receipt['schema_version'], target: string,
  allowed: ReadonlySet<string>): { receipt: Receipt | null; errors: readonly string[] } {
  const values = records(output).filter(row => row.schema_version === version)
  if (values.length !== 1) return { receipt: null, errors: ['receipt:exactly_one_required'] }
  const parsed = (version === 'independent-review-receipt.v2' ? independentReviewReceiptV2Schema : legacyReceiptSchema).safeParse(values[0])
  if (!parsed.success) return { receipt: null, errors: parsed.error.issues.slice(0, 16).map(issue => {
    const expected = 'options' in issue && Array.isArray(issue.options) ? `:expected=${issue.options.join('|')}` : ''
    return `${issue.path.join('.') || 'receipt'}:${issue.code}${expected}`
  }) }
  if (parsed.data.target_claim !== target) return { receipt: null, errors: ['target_claim:frozen_target_mismatch'] }
  if (!reviewReceiptHasValidReferences(parsed.data, allowed)) return { receipt: null, errors: ['receipt:references_or_issue_semantics_invalid'] }
  return { receipt: parsed.data, errors: [] }
}

/** A strict receipt is still a finding, never proof of financial qualification. */
export function reviewReceiptHasValidReferences(receipt: Receipt, allowed: ReadonlySet<string>): boolean {
  const valid = (refs: readonly string[]) => refs.length === new Set(refs).size && refs.every(ref => allowed.has(ref))
  if (!valid(receipt.evidence_refs) || !receipt.challenge.trim() || !receipt.limitations.every(item => item.trim())) return false
  if (receipt.schema_version === 'independent-review-receipt.v1') return true
  if (receipt.issues.length === 0 && receipt.resolution !== 'accepted') return false
  if (!receipt.reviewer_version.trim() || receipt.issues.length !== new Set(receipt.issues.map(issue => issue.issue_id)).size) return false
  return receipt.issues.every(issue => issue.issue_id.trim() && issue.reason.trim()
    && valid(issue.evidence_refs) && valid(issue.resolution_evidence_refs)
    && issue.blocking_scope.length === new Set(issue.blocking_scope).size
    && (issue.status !== 'answered' || issue.disposition === 'accepted')
    && (issue.status !== 'rejected' || issue.disposition === 'rebutted')
    && (!['open', 'deferred'].includes(issue.status) || issue.disposition === 'unresolved'))
}
type RecordValue = Record<string, unknown>
function record(value: unknown): RecordValue | null { return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as RecordValue : null }
function decode(value: unknown): unknown {
  if (typeof value !== 'string') return value
  if (Buffer.byteLength(value, 'utf8') > 1_000_000) return null
  try { return JSON.parse(value) } catch { return null }
}
function records(value: unknown, depth = 0): RecordValue[] {
  if (depth > 12) return []
  const decoded = decode(value)
  if (Array.isArray(decoded)) return decoded.flatMap(item => records(item, depth + 1))
  const row = record(decoded)
  return row ? [row, ...Object.values(row).flatMap(item => records(item, depth + 1))] : []
}
function field(row: RecordValue, names: string[]): string | null {
  for (const name of names) { if (typeof row[name] === 'string' && row[name]) return row[name] as string }
  return null
}
function callIdentity(event: SessionEventLike): { id: string; name: string; arguments: unknown } | null {
  const rows = [event.data, ...records(event.data).filter(row => row.type === 'tool-call' || row.type === 'tool_call')]
  for (const row of rows) {
    const id = field(row, ['toolCallId', 'callId', 'id']), name = field(row, ['toolName', 'name'])
    if (id && name) return { id, name, arguments: decode(row.arguments) }
  }
  return null
}
function successfulResult(event: SessionEventLike, callId: string): boolean {
  if (!['tool/result', 'tool/call-result'].includes(event.type)) return false
  if (event.data.error != null || event.data.isError === true || event.data.status === 'error') return false
  const rows = returnedRows(event, callId)
  return rows.length === 1 && !isFailed(rows[0]!)
}
function rpc(event: SessionEventLike): string | null {
  if (event.type !== 'user/message') return null
  const source = record(event.data.source)
  return source?.kind === 'user' && typeof source.rpcId === 'string' ? source.rpcId : null
}
function canonical(value: unknown): string {
  const sort = (item: unknown): unknown => Array.isArray(item) ? item.map(sort)
    : record(item) ? Object.fromEntries(Object.entries(item as RecordValue).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0).map(([key, child]) => [key, sort(child)])) : item
  return JSON.stringify(sort(value))
}
function normalized(event: SessionEventLike, normalize: (value: unknown) => unknown): ResearchSynthesisCandidate | null {
  const args = record(callIdentity(event)?.arguments)
  const candidate = researchSynthesisCandidateSchema.safeParse(normalize(args?.candidate))
  return candidate.success ? candidate.data : null
}
export type FinalReviewGateMetadata = {
  readonly schema_version: 'decision-hub-final-review-gate.v1'
  readonly status: 'matched' | 'unreviewed'
  readonly reason: 'exact_target' | 'review_attempt_used' | 'subagent_budget_exhausted' | 'review_instruction_exhausted' | 'frozen_candidate_changed' | 'continuation_candidate_changed' | 'no_causal_candidate'
  readonly binding: CancellationBinding
  readonly candidate_json: string
  readonly candidate_sha256: string
  readonly review_receipt_hash: string | null
  readonly review_call_id: string | null
}

const REQUIRED = 'decision_hub_final_review_required'
const bindingSchema = z.object({ runId: z.string().min(1), requestHash: z.string().regex(/^[a-f0-9]{64}$/),
  sessionId: z.string().min(1), requestId: z.string().min(1), generation: z.number().int().min(1) }).strict()
const metadataSchema = z.object({ schema_version: z.literal('decision-hub-final-review-gate.v1'),
  status: z.enum(['matched', 'unreviewed']), reason: z.enum(['exact_target', 'review_attempt_used', 'subagent_budget_exhausted',
    'review_instruction_exhausted', 'frozen_candidate_changed', 'continuation_candidate_changed', 'no_causal_candidate']),
  binding: bindingSchema, candidate_json: z.string().max(1_000_000), candidate_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  review_receipt_hash: z.string().regex(/^[a-f0-9]{64}$/).nullable(), review_call_id: z.string().min(1).nullable(),
}).strict()
const synthesisResultSchema = z.object({ schema_version: z.literal('decision-hub-synthesis-tool-result.v1'),
  candidate: researchSynthesisCandidateSchema, review_gate: metadataSchema }).strict()
const foregroundSchema = z.object({ kind: z.literal('foreground'), runId: z.string().min(1), output: z.array(z.unknown()) }).strict()
const frozenReviewResultV1Schema = z.object({ schema_version: z.literal('decision-hub-frozen-review-result.v1'),
  binding: bindingSchema, freeze_call_id: z.string().min(1), freeze_seq: z.number().int().min(0),
  candidate_json: z.string().max(1_000_000), candidate_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  expected_target_claim: z.string().min(1), actual_prompt: z.string().max(1_000_000),
  actual_prompt_sha256: z.string().regex(/^[a-f0-9]{64}$/), child_session_id: z.string().min(1), original_output: foregroundSchema,
}).strict()
const repairSchema = z.object({ schema_version: z.literal('decision-hub-review-schema-repair.v1'), attempt: z.literal(1),
  child_parent_session_id: z.string().min(1), invalid_output_json: z.string().max(1_000_000),
  invalid_output_sha256: z.string().regex(/^[a-f0-9]{64}$/), validation_errors: z.array(z.string().min(1).max(512)).min(1).max(16),
  repair_prompt: z.string().max(32_000), repair_prompt_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  event_start_seq: z.number().int().min(0), event_end_seq: z.number().int().min(0),
  events_json: z.string().max(1_000_000), events_sha256: z.string().regex(/^[a-f0-9]{64}$/),
}).strict()
const frozenReviewResultV2Schema = frozenReviewResultV1Schema.extend({
  schema_version: z.literal('decision-hub-frozen-review-result.v2'), schema_repair: repairSchema.nullable(),
}).strict()
export const frozenReviewResultSchema = z.union([frozenReviewResultV1Schema, frozenReviewResultV2Schema])

/** Exact one child-owned follow-up suffix. This does not attest model understanding. */
export function validFrozenReviewRepair(wrapper: z.infer<typeof frozenReviewResultSchema>, allowed: ReadonlySet<string>): boolean {
  if (wrapper.schema_version === 'decision-hub-frozen-review-result.v1' || wrapper.schema_repair === null) return true
  const repair = wrapper.schema_repair
  if (repair.child_parent_session_id !== wrapper.binding.sessionId || hash(repair.invalid_output_json) !== repair.invalid_output_sha256
    || hash(repair.repair_prompt) !== repair.repair_prompt_sha256 || hash(repair.events_json) !== repair.events_sha256) return false
  const before = foregroundSchema.safeParse(decode(repair.invalid_output_json)), suffix = decode(repair.events_json)
  if (!before.success || before.data.runId !== wrapper.child_session_id || !Array.isArray(suffix) || suffix.length === 0) return false
  if (validateFrozenReviewerOutput(before.data.output, 'independent-review-receipt.v2', wrapper.expected_target_claim, allowed).receipt !== null) return false
  const events = suffix.map(record)
  if (events.some(event => event === null || !Number.isSafeInteger(event.seq))
    || events.some((event, index) => index > 0 && Number(event!.seq) <= Number(events[index - 1]!.seq))
    || events[0]!.seq !== repair.event_start_seq || events.at(-1)!.seq !== repair.event_end_seq) return false
  const prompts = events.filter(event => event!.type === 'user/message')
  const ends = events.filter(event => event!.type === 'turn/end')
  if (prompts.length !== 1 || ends.length !== 1 || record(record(ends[0]!.data)?.reason)?.kind !== 'completed') return false
  const message = record(record(prompts[0]!.data)?.message) ?? record(prompts[0]!.data)
  if (record(message?.source)?.kind !== 'user' || canonical(message?.content) !== canonical([{ type: 'text', text: repair.repair_prompt }])) return false
  const answers = events.filter(event => event!.type === 'assistant/message').map(event => record(record(event!.data)?.message)?.content)
    .filter(content => Array.isArray(content) && content.length > 0)
  return answers.length > 0 && canonical(answers.at(-1)) === canonical(wrapper.original_output.output)
}
const reviewInputSchema = z.object({ schema_version: z.literal('decision-hub-frozen-review-input.v1'),
  candidate_sha256: z.string().regex(/^[a-f0-9]{64}$/), expected_target_claim: z.string().min(1),
  frozen_candidate: researchSynthesisCandidateSchema }).strict()
function hash(value: string): string { return createHash('sha256').update(value, 'utf8').digest('hex') }
function sameBinding(value: CancellationBinding, expected: CancellationBinding): boolean { return canonical(value) === canonical(expected) }

// Read only the actual returned Tool payload. Do not treat a quoted wrapper in
// model prose, the child's research text, or arbitrary nested properties as it.
function returnedRows(event: SessionEventLike, callId: string): RecordValue[] {
  if (!['tool/result', 'tool/call-result'].includes(event.type)) return []
  const message = record(event.data.message)
  const items = Array.isArray(message?.content) ? message.content : []
  const typed = items.flatMap(item => { const row = record(item); return row && ['tool-result', 'tool_result'].includes(String(row.type)) ? [row] : [] })
  return (typed.length ? typed : [event.data]).filter(row => field(row, ['toolCallId', 'callId', 'id']) === callId)
}
// Official pruning appends a display replacement of the same durable message;
// it is not a second tool execution. Retain the original full result as proof.
function prunedResultProjection(events: readonly SessionEventLike[], call: SessionEventLike, event: SessionEventLike): boolean {
  const id = callIdentity(call)?.id, metadata = record(event), surface = record(metadata?.surfaceOp)
  if (!id || event.type !== 'tool/result' || !surface || surface.op !== 'replace'
    || !Number.isSafeInteger(surface.start) || surface.start !== surface.end
    || canonical(surface) !== canonical({ op: 'replace', start: surface.start, end: surface.start })
    || canonical(metadata?.sourceEventSeqs) !== canonical([surface.start])) return false
  const originals = events.filter(item => item.seq === surface.start && item.seq > call.seq && item.seq < event.seq)
  const prunes = events.filter(item => item.seq === event.seq - 1 && item.type === 'compaction/prune')
  if (originals.length !== 1 || prunes.length !== 1) return false
  const original = originals[0]!, prune = prunes[0]!, originalMeta = record(original)
  if (original.type !== 'tool/result' || originalMeta?.surfaceOp !== 'append'
    || canonical(originalMeta.sourceEventSeqs) !== canonical([call.seq])
    || canonical(prune.data.shadowedRange) !== canonical({ start: original.seq, end: original.seq })
    || canonical(prune.data.shadowedSeqs) !== canonical([original.seq])) return false
  const before = record(original.data.message), after = record(event.data.message)
  const source = record(before?.source)
  if (!before || !after || typeof before.id !== 'string' || !before.id
    || source?.kind !== 'tool' || source.callId !== id
    || !Number.isSafeInteger(original.data.turn) || !Number.isSafeInteger(original.data.step)) return false
  const { message: originalMessage, ...originalData } = original.data
  const { message: replacementMessage, ...replacementData } = event.data
  const { content: originalContent, ...originalIdentity } = before
  const { content: replacementContent, ...replacementIdentity } = after
  if (canonical(originalData) !== canonical(replacementData) || canonical(originalIdentity) !== canonical(replacementIdentity)
    || !Array.isArray(originalContent) || originalContent.length !== 1
    || !Array.isArray(replacementContent) || replacementContent.length !== 1) return false
  const originalRows = returnedRows(original, id), replacementRows = returnedRows(event, id)
  if (originalRows.length !== 1 || replacementRows.length !== 1
    || !successfulResult(original, id) || !successfulResult(event, id)) return false
  const { content: full, ...originalRow } = originalRows[0]!
  const { content: shortened, ...replacementRow } = replacementRows[0]!
  if (canonical(originalRow) !== canonical(replacementRow) || !Array.isArray(full) || !Array.isArray(shortened)
    || full.length !== shortened.length || full.length === 0) return false
  let shrunk = false
  for (let index = 0; index < full.length; index++) {
    const sourceBlock = record(full[index]), displayBlock = record(shortened[index])
    if (!sourceBlock || !displayBlock) return false
    if (sourceBlock.type !== 'text') { if (canonical(sourceBlock) !== canonical(displayBlock)) return false; continue }
    const { text: sourceText, ...sourceFields } = sourceBlock, { text: displayText, ...displayFields } = displayBlock
    if (canonical(sourceFields) !== canonical(displayFields) || typeof sourceText !== 'string' || typeof displayText !== 'string'
      || Array.from(displayText).length > Array.from(sourceText).length) return false
    shrunk ||= Array.from(displayText).length < Array.from(sourceText).length
  }
  return shrunk
}
function originalResultEvents(events: readonly SessionEventLike[], call: SessionEventLike): SessionEventLike[] {
  const id = callIdentity(call)?.id
  if (!id) return []
  const originals: SessionEventLike[] = []
  for (const event of events.filter(item => item.seq > call.seq && returnedRows(item, id).length > 0)) {
    const surface = record(event)?.surfaceOp
    if (surface === undefined || surface === 'append') originals.push(event)
    else if (!prunedResultProjection(events, call, event)) return []
  }
  return originals
}
function returnedPayloads(event: SessionEventLike, callId: string): unknown[] {
  return returnedRows(event, callId).flatMap(row => {
    if (Array.isArray(row.content)) return row.content.flatMap(block => {
      const item = record(block)
      return item?.type === 'text' && typeof item.text === 'string' ? [decode(item.text)] : []
    })
    return ['value', 'result', 'output'].flatMap(key => row[key] !== undefined ? [decode(row[key])] : [])
  })
}
function isFailed(row: RecordValue): boolean { return row.error != null || row.isError === true || row.status === 'error' }
function requiredPair(events: readonly SessionEventLike[], call: SessionEventLike): boolean {
  const identity = callIdentity(call)
  if (!identity) return false
  const results = originalResultEvents(events, call)
  if (results.length !== 1) return false
  const result = results[0]!
  return returnedRows(result, identity.id).some(row => {
    if (!isFailed(row) && !isFailed(result.data)) return false
    const content = row.content
    if (Array.isArray(content) && content.length === 1) {
      const block = record(content[0])
      return block?.type === 'text' && (block.text === REQUIRED || block.text === `Error: ${REQUIRED}`)
    }
    return record(row.error)?.code === REQUIRED || row.error_code === REQUIRED
  })
}
function entries(candidate: ResearchSynthesisCandidate): { loc: string[]; evidence_ref: string }[] {
  const result: { loc: string[]; evidence_ref: string }[] = []
  const append = (refs: readonly string[], prefix: string[]) => refs.forEach((ref, index) => result.push({ loc: [...prefix, String(index)], evidence_ref: ref }))
  if (candidate.causal_case) {
    append(candidate.causal_case.evidence_refs, ['causal_case', 'evidence_refs'])
    for (const name of ['main_chain', 'opposite_chain'] as const) candidate.causal_case[name].forEach((link, index) => append(link.evidence_refs, ['causal_case', name, String(index), 'evidence_refs']))
  }
  candidate.horizons.forEach((horizon, index) => append(horizon.evidence_refs, ['horizons', String(index), 'evidence_refs']))
  return result
}

/** Match the native accepted-only mapper boundary; the final Graph still checks originals. */
type NativeFact = ResearchCapabilityResult['facts'][number]
export function trustedSynthesisEvidence(context: SynthesisReviewContext): { ids: readonly string[]; evidence: readonly EvidenceCandidate[]; facts: readonly NativeFact[] } {
  if (!Array.isArray(context.admittedEvidence)) throw new Error('decision_hub_review_context_evidence_unavailable')
  const byId = new Map<string, EvidenceCandidate>(), fingerprints = new Map<string, string>()
  const factsById = new Map<string, NativeFact>()
  const allowedCapabilities = new Set(context.request.allowed_capabilities)
  const events = [...context.events].sort((a, b) => a.seq - b.seq)
  const calls = events.filter(event => event.type === 'tool/call' && ['decision_hub_research', 'research_capability_execute'].some(name => callIdentity(event)?.name.endsWith(name)))
  for (const call of calls) {
    const identity = callIdentity(call)!
    if (calls.filter(item => callIdentity(item)?.id === identity.id).length !== 1) throw new Error('decision_hub_review_capability_pair_ambiguous')
    for (const event of originalResultEvents(events, call).filter(item => successfulResult(item, identity.id))) {
      for (const payload of returnedPayloads(event, identity.id)) {
        const parsed = researchCapabilityResultSchema.safeParse(payload)
        if (!parsed.success || !allowedCapabilities.has(parsed.data.capability_id)) continue
        const args = record(identity.arguments)
        const declaredRequest = args ? field(args, ['request_id', 'requestId']) : null
        const requestId = parsed.data.request_id, productRequest = context.request.request_id
        if (requestId !== productRequest && !requestId.startsWith(`${productRequest}:`) && requestId !== identity.id && requestId !== declaredRequest) continue
        for (const fact of parsed.data.facts) {
          const previous = factsById.get(fact.fact_id)
          if (previous && canonical(previous) !== canonical(fact)) throw new Error('decision_hub_review_capability_fact_conflict')
          factsById.set(fact.fact_id, fact)
        }
        for (const item of parsed.data.evidence_candidates) {
          if (item.research_session_id !== context.binding.sessionId) continue
          const fingerprint = canonical(item), previous = fingerprints.get(item.evidence_id)
          if (previous !== undefined && previous !== fingerprint) throw new Error('decision_hub_review_capability_evidence_conflict')
          fingerprints.set(item.evidence_id, fingerprint)
          byId.set(item.evidence_id, item)
        }
      }
    }
  }
  const rows = new Map<string, EvidenceCandidate>()
  for (const item of context.admittedEvidence) {
    if (rows.has(item.evidence_id)) throw new Error('decision_hub_review_durable_evidence_conflict')
    rows.set(item.evidence_id, item)
  }
  const evidence = [...byId.values()].filter(item => {
    const durable = rows.get(item.evidence_id)
    return item.quality === 'accepted' && durable?.quality === 'accepted'
      && durable.research_session_id === context.binding.sessionId && durable.content_hash === item.content_hash
      && durable.requirement_id === item.requirement_id && durable.tool_call_id === item.tool_call_id
  }).sort((a, b) => a.evidence_id.localeCompare(b.evidence_id))
  const ids = Object.freeze([...new Set([...context.request.input_evidence.map(item => item.evidence_id), ...evidence.map(item => item.evidence_id)])].sort())
  const facts = [...factsById.values()].filter(item => item.quality === 'accepted' && evidence.some(source => source.evidence_id === item.evidence_id))
  return { ids, evidence: Object.freeze(evidence), facts: Object.freeze(facts) }
}
export function synthesisEvidenceRefErrors(candidate: ResearchSynthesisCandidate, allowedIds: readonly string[]): readonly { loc: string[]; type: 'evidence_ref_unattested'; msg: string; evidence_ref: string }[] {
  const allowed = new Set(allowedIds)
  return entries(candidate).filter(item => !allowed.has(item.evidence_ref)).map(item => ({ ...item, type: 'evidence_ref_unattested', msg: `${item.evidence_ref} is not an allowed Evidence ID` }))
}
function assertRefs(candidate: ResearchSynthesisCandidate, allowedIds: readonly string[]): void {
  const errors = synthesisEvidenceRefErrors(candidate, allowedIds)
  if (errors.length) throw new Error(`decision_hub_synthesis_evidence_ref_unattested ${JSON.stringify({ error_code: 'decision_hub_synthesis_evidence_ref_unattested', errors, allowed_evidence_ids: allowedIds })}`)
}
function successfulFreeze(events: readonly SessionEventLike[], call: SessionEventLike, binding: CancellationBinding, candidate: ResearchSynthesisCandidate): boolean {
  const id = callIdentity(call)?.id
  if (!id) return false
  const results = originalResultEvents(events, call)
  if (results.length !== 1 || !successfulResult(results[0]!, id)) return false
  const wrappers = returnedPayloads(results[0]!, id).flatMap(payload => { const parsed = synthesisResultSchema.safeParse(payload); return parsed.success ? [parsed.data] : [] })
  if (wrappers.length !== 1) return false
  const wrapper = wrappers[0]!, meta = wrapper.review_gate
  const candidateJson = JSON.stringify(candidate)
  return sameBinding(meta.binding, binding) && canonical(wrapper.candidate) === canonical(candidate)
    && meta.candidate_json === candidateJson && meta.candidate_sha256 === hash(candidateJson)
}
type Freeze = { call: SessionEventLike; candidate: ResearchSynthesisCandidate }
type HorizonTimeIssue = { readonly loc: readonly string[]; readonly code: string }
export type HorizonTimeAdmission = {
  readonly reference_at: string | null
  readonly reference_basis: 'native_tool_call' | 'pit_cutoff_at' | 'unavailable'
  readonly issues: readonly HorizonTimeIssue[]
}

// Preserve sub-millisecond offsets when comparing the frozen replay cutoff.
// Model timestamps must carry an explicit zone; daily candle dates are not clocks.
function horizonInstant(value: unknown): bigint | null {
  if (typeof value !== 'string') return null
  const parts = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$/.exec(value)
  if (!parts) return null
  const milliseconds = Date.parse(`${parts[1]}${parts[3]}`)
  return Number.isFinite(milliseconds)
    ? BigInt(milliseconds) * 1_000_000n + BigInt((parts[2] ?? '').padEnd(9, '0'))
    : null
}

/** Early time admission only. Hub completeness, quality and financial gates still apply. */
export function horizonTimeAdmission(context: SynthesisReviewContext, candidate: ResearchSynthesisCandidate, call: SessionEventLike): HorizonTimeAdmission {
  let referenceAt: string | null = null
  let referenceBasis: HorizonTimeAdmission['reference_basis'] = 'unavailable'
  if (context.request.execution_mode === 'replay') {
    referenceAt = context.request.pit_cutoff_at
    referenceBasis = 'pit_cutoff_at'
  } else if (context.request.execution_mode === 'live' && Number.isSafeInteger(call.time)
    && Math.abs(call.time) <= 8_640_000_000_000_000) {
    referenceAt = new Date(call.time).toISOString()
    referenceBasis = 'native_tool_call'
  }
  const reference = horizonInstant(referenceAt), issues: HorizonTimeIssue[] = []
  if (reference === null) issues.push({ loc: ['reference_at'], code: 'horizon_reference_timezone_invalid' })
  candidate.horizons.forEach((item, index) => {
    const review = horizonInstant(item.next_review_at), expiry = horizonInstant(item.expires_at)
    if (review === null) issues.push({ loc: ['horizons', String(index), 'next_review_at'], code: 'horizon_review_timezone_invalid' })
    if (expiry === null) issues.push({ loc: ['horizons', String(index), 'expires_at'], code: 'horizon_expiry_timezone_invalid' })
    if (reference !== null && review !== null && review <= reference) {
      issues.push({ loc: ['horizons', String(index), 'next_review_at'], code: 'horizon_review_not_after_reference' })
    }
    if (review !== null && expiry !== null && review > expiry) {
      issues.push({ loc: ['horizons', String(index), 'next_review_at'], code: 'horizon_review_after_expiry' })
    }
  })
  return { reference_at: referenceAt, reference_basis: referenceBasis, issues }
}

function horizonTimeError(admission: HorizonTimeAdmission): string {
  return `decision_hub_horizon_time_invalid:${JSON.stringify(admission)}; Correct the reported time fields and resubmit before the single reviewer within the original remaining tool/deadline budgets. A daily data timestamp or future execution deadline is not the live reference. If the reviewer already ran, preserve the bounded result; do not start another reviewer.`
}

function assertHorizonTimes(context: SynthesisReviewContext, candidate: ResearchSynthesisCandidate, call: SessionEventLike): void {
  const admission = horizonTimeAdmission(context, candidate, call)
  if (admission.issues.length) throw new Error(horizonTimeError(admission))
}

export function qualifiedFrozenCandidate(context: SynthesisReviewContext, window: readonly SessionEventLike[], allowedIds: readonly string[], binding = context.binding, admissionCall?: SessionEventLike): Freeze | null {
  for (const call of window) {
    if (call.type !== 'tool/call' || callIdentity(call)?.name !== 'decision_hub_synthesis_submit') continue
    const candidate = normalized(call, normalizeSynthesisCandidate)
    if (!candidate || candidate.causal_case === null || candidate.horizons.length !== 3
      || candidate.horizons.some((item, index) => item.horizon !== ['30m', '24h', '72h'][index])
      || candidate.request_id !== context.request.request_id || synthesisEvidenceRefErrors(candidate, allowedIds).length
      || horizonTimeAdmission(context, candidate, admissionCall ?? call).issues.length) continue
    if (requiredPair(window, call) || successfulFreeze(window, call, binding, candidate)) return { call, candidate }
  }
  return null
}
function authorizedWindow(context: SynthesisReviewContext, currentCallId: string, name: string): { events: SessionEventLike[]; call: SessionEventLike; prompts: SessionEventLike[]; latest: SessionEventLike; window: SessionEventLike[] } {
  const binding = context.binding, ids = deterministicIds(binding.runId, binding.requestHash, binding.generation)
  if (ids.sessionId !== binding.sessionId || ids.requestId !== binding.requestId || context.request.run_id !== binding.runId || context.request.request_id !== `research-request:${binding.runId}`) throw new Error('decision_hub_synthesis_binding_mismatch')
  const events = [...context.events].sort((a, b) => a.seq - b.seq)
  const current = events.filter(event => event.type === 'tool/call' && callIdentity(event)?.id === currentCallId && callIdentity(event)?.name === name)
  if (current.length !== 1) throw new Error('decision_hub_synthesis_call_unavailable')
  const call = current[0]!, prompts = events.filter(event => event.seq < call.seq && rpc(event) !== null), latest = prompts.at(-1)
  if (!latest || rpc(latest) !== binding.requestId) throw new Error('decision_hub_synthesis_prompt_mismatch')
  return { events, call, prompts, latest, window: events.filter(event => event.seq > latest.seq && event.seq < call.seq) }
}
function reviewerMatchedBody(events: readonly SessionEventLike[], call: SessionEventLike, freeze: Freeze, candidate: ResearchSynthesisCandidate, binding: CancellationBinding, allowed: ReadonlySet<string>) {
  const identity = callIdentity(call)
  if (!identity || call.seq <= freeze.call.seq) return null
  const results = originalResultEvents(events, call)
  if (results.length !== 1 || !successfulResult(results[0]!, identity.id)) return null
  const wrappers = returnedPayloads(results[0]!, identity.id).flatMap(payload => { const parsed = frozenReviewResultSchema.safeParse(payload); return parsed.success ? [parsed.data] : [] })
  if (wrappers.length !== 1) return null
  const wrapper = wrappers[0]!, candidateJson = JSON.stringify(candidate)
  if (!sameBinding(wrapper.binding, binding) || wrapper.freeze_call_id !== callIdentity(freeze.call)?.id || wrapper.freeze_seq !== freeze.call.seq
    || canonical(freeze.candidate) !== canonical(candidate) || wrapper.candidate_json !== candidateJson || wrapper.candidate_sha256 !== hash(candidateJson)
    || wrapper.expected_target_claim !== candidate.causal_case?.thesis || wrapper.actual_prompt_sha256 !== hash(wrapper.actual_prompt)) return null
  if (!validFrozenReviewRepair(wrapper, allowed)) return null
  const lines = wrapper.actual_prompt.split('\n')
  const starts = lines.flatMap((line, index) => line === 'BEGIN_FROZEN_REVIEW_CONTROL_JSON' ? [index] : [])
  const finishes = lines.flatMap((line, index) => line === 'END_FROZEN_REVIEW_CONTROL_JSON' ? [index] : [])
  if (starts.length !== 1 || finishes.length !== 1 || finishes[0] !== starts[0]! + 2) return null
  const inputText = lines[starts[0]! + 1]!
  const input = reviewInputSchema.safeParse(decode(inputText))
  if (!input.success || input.data.candidate_sha256 !== hash(candidateJson) || input.data.expected_target_claim !== candidate.causal_case?.thesis || canonical(input.data.frozen_candidate) !== canonical(candidate)) return null
  const output = foregroundSchema.safeParse(wrapper.original_output)
  if (!output.success || output.data.runId !== wrapper.child_session_id) return null
  const valid = records(output.data.output).flatMap(row => {
    if (!['independent-review-receipt.v1', 'independent-review-receipt.v2'].includes(String(row.schema_version))) return []
    const parsed = receiptSchema.safeParse(row)
    return parsed.success && reviewReceiptHasValidReferences(parsed.data, allowed) ? [parsed.data] : []
  })
  if (valid.length !== 1) return null
  const receipt = valid[0]!
  return receipt.target_claim === candidate.causal_case?.thesis && receipt.evidence_refs.every(ref => allowed.has(ref))
    ? { receipt, wrapper, result_seq: results[0]!.seq } : null
}
function reviewerMatched(events: readonly SessionEventLike[], call: SessionEventLike, freeze: Freeze, candidate: ResearchSynthesisCandidate, binding: CancellationBinding, allowed: ReadonlySet<string>): Receipt | null {
  return reviewerMatchedBody(events, call, freeze, candidate, binding, allowed)?.receipt ?? null
}

export interface ProtectedRootReviewBody {
  readonly schema_version: 'decision-hub-protected-review-body.v1'
  readonly run_id: string
  readonly generation: number
  readonly root_session_id: string
  readonly request_hash: string
  readonly review_call_id: string
  readonly review_call_seq: number
  readonly review_result_seq: number
  readonly frozen_candidate_sha256: string
  readonly wrapper_sha256: string
  readonly receipt_sha256: string
  readonly receipt: z.infer<typeof independentReviewReceiptV2Schema>
}

/** Protection is rebuilt from authenticated current context, never read-latest. */
export function protectedRootReviewBodies(context: SynthesisReviewContext): readonly ProtectedRootReviewBody[] {
  const events = [...context.events].sort((a, b) => a.seq - b.seq)
  const ids = deterministicIds(context.binding.runId, context.binding.requestHash, context.binding.generation)
  if (ids.sessionId !== context.binding.sessionId || ids.requestId !== context.binding.requestId
    || context.request.run_id !== context.binding.runId) throw new Error('decision_hub_protected_review_binding_invalid')
  const latest = events.filter(event => rpc(event) !== null).at(-1)
  if (!latest || rpc(latest) !== context.binding.requestId) throw new Error('decision_hub_protected_review_prompt_invalid')
  const window = events.filter(event => event.seq > latest.seq)
  const trusted = trustedSynthesisEvidence(context), allowed = new Set(trusted.ids)
  const freeze = qualifiedFrozenCandidate(context, window, trusted.ids)
  if (!freeze) return []
  const matches = window.filter(call => call.type === 'tool/call' && callIdentity(call)?.name === 'subagent_reviewer')
    .flatMap(call => {
      const matched = reviewerMatchedBody(events, call, freeze, freeze.candidate, context.binding, allowed)
      if (!matched || matched.receipt.schema_version !== 'independent-review-receipt.v2') return []
      return [{ schema_version: 'decision-hub-protected-review-body.v1' as const, run_id: context.binding.runId,
        generation: context.binding.generation, root_session_id: context.binding.sessionId, request_hash: context.binding.requestHash,
        review_call_id: callIdentity(call)!.id, review_call_seq: call.seq, review_result_seq: matched.result_seq,
        frozen_candidate_sha256: matched.wrapper.candidate_sha256, wrapper_sha256: hash(canonical(matched.wrapper)),
        receipt_sha256: hash(canonical(matched.receipt)), receipt: matched.receipt }]
    })
  if (matches.length > 1) throw new Error('decision_hub_protected_review_ambiguous')
  return matches
}
export interface QualifiedReviewerContext {
  readonly context: SynthesisReviewContext
  readonly candidate: ResearchSynthesisCandidate
  readonly candidate_json: string
  readonly candidate_sha256: string
  readonly freeze_call_id: string
  readonly freeze_seq: number
  readonly trusted_evidence_ids: readonly string[]
  readonly evidence_digest: string
}
function evidenceDigest(context: SynthesisReviewContext, trusted: ReturnType<typeof trustedSynthesisEvidence>): string {
  const inputs = context.request.input_evidence.map(item => ({ origin: 'frozen_input', evidence: item }))
  const acquired = trusted.evidence.map(item => ({ origin: 'accepted_acquisition', evidence: item }))
  const facts = trusted.facts
  const keptEvidence: (typeof inputs[number] | typeof acquired[number])[] = [], keptFacts: NativeFact[] = []
  const base = { evidence: keptEvidence, facts: keptFacts, omitted_evidence_count: inputs.length + acquired.length, omitted_fact_count: facts.length }
  for (const item of [...inputs, ...acquired]) {
    keptEvidence.push(item); base.omitted_evidence_count -= 1
    if (Buffer.byteLength(JSON.stringify(base), 'utf8') > 256_000) { keptEvidence.pop(); base.omitted_evidence_count += 1 }
  }
  for (const item of facts) {
    keptFacts.push(item); base.omitted_fact_count -= 1
    if (Buffer.byteLength(JSON.stringify(base), 'utf8') > 256_000) { keptFacts.pop(); base.omitted_fact_count += 1 }
  }
  return JSON.stringify(base)
}
// An early call rejected before a qualified freeze cannot have started a child.
// Prove that from the exact original native failure and its authorized prefix;
// an arbitrary error string, missing result, or a post-freeze failure never exempts an attempt.
function reviewerAttemptSpent(context: SynthesisReviewContext, call: SessionEventLike): boolean {
  if (context.binding.generation !== 1) return true
  const id = callIdentity(call)?.id
  if (!id) return true
  try {
    const view = authorizedWindow(context, id, 'subagent_reviewer')
    const results = originalResultEvents(view.events, call)
    if (results.length !== 1) return true
    const result = results[0]!, meta = record(result), message = record(result.data.message), source = record(message?.source)
    const rows = returnedRows(result, id)
    if (result.type !== 'tool/result' || meta?.surfaceOp !== 'append'
      || canonical(meta.sourceEventSeqs) !== canonical([call.seq])
      || typeof message?.id !== 'string' || !message.id || source?.kind !== 'tool' || source.callId !== id
      || rows.length !== 1 || rows[0]!.type !== 'tool-result' || rows[0]!.isError !== true
      || result.data.error != null || rows[0]!.error != null || rows[0]!.status === 'error') return true
    const content = rows[0]!.content
    if (!Array.isArray(content) || content.length !== 1) return true
    const block = record(content[0])
    if (!block) return true
    const prefix = { ...context, events: view.events.filter(event => event.seq < call.seq) }
    const trusted = trustedSynthesisEvidence(prefix)
    const freeze = qualifiedFrozenCandidate(prefix, view.window, trusted.ids)
    if (canonical(block) === canonical({ type: 'text', text: 'Error: decision_hub_reviewer_qualified_freeze_required' })) return freeze !== null
    // Only an exact official pre-launch time rejection exempts this attempt.
    // Missing/ambiguous results and arbitrary error strings still spend it.
    if (freeze !== null) {
      const admission = horizonTimeAdmission(prefix, freeze.candidate, call)
      if (admission.issues.length && canonical(block) === canonical({ type: 'text', text: `Error: ${horizonTimeError(admission)}` })) return false
    }
    return true
  } catch { return true }
}
export async function readQualifiedReviewerContext(root: object, agent: ModelAgentLineage, currentCallId: string, signal: AbortSignal): Promise<QualifiedReviewerContext> {
  const reader = readers.get(root)?.current
  if (!reader) throw new Error('decision_hub_reviewer_reader_unavailable')
  const context = await reader(agent, signal)
  signal.throwIfAborted()
  const view = authorizedWindow(context, currentCallId, 'subagent_reviewer')
  if (context.binding.generation !== 1) throw new Error('decision_hub_reviewer_budget_used')
  // The current real reviewer call is included in the immutable log. Count
  // every started or uncertain attempt. Only a proved pre-launch rejection is recoverable.
  const attempts = view.events.filter(event => event.seq < view.call.seq && event.type === 'tool/call')
  if (attempts.some(event => callIdentity(event)?.name === 'subagent_reviewer' && reviewerAttemptSpent(context, event))) throw new Error('decision_hub_reviewer_budget_used')
  if (attempts.filter(event => ['subagent', 'dsh.internal.subagent'].includes(callIdentity(event)?.name ?? '')).length >= context.request.execution_budget.max_subagents) throw new Error('decision_hub_reviewer_subagent_budget_exhausted')
  const trusted = trustedSynthesisEvidence(context)
  const freeze = qualifiedFrozenCandidate(context, view.window, trusted.ids, context.binding, view.call)
  if (!freeze) {
    const previous = qualifiedFrozenCandidate(context, view.window, trusted.ids)
    if (previous) assertHorizonTimes(context, previous.candidate, view.call)
    throw new Error('decision_hub_reviewer_qualified_freeze_required')
  }
  assertHorizonTimes(context, freeze.candidate, view.call)
  const candidateJson = JSON.stringify(freeze.candidate)
  return { context, candidate: freeze.candidate, candidate_json: candidateJson, candidate_sha256: hash(candidateJson),
    freeze_call_id: callIdentity(freeze.call)!.id, freeze_seq: freeze.call.seq, trusted_evidence_ids: trusted.ids, evidence_digest: evidenceDigest(context, trusted) }
}

export function evaluateFinalReviewGate(context: SynthesisReviewContext, candidate: ResearchSynthesisCandidate, currentCallId: string, normalize: (value: unknown) => unknown): FinalReviewGateMetadata {
  const { events, call, prompts, latest, window } = authorizedWindow(context, currentCallId, 'decision_hub_synthesis_submit')
  if (context.request.request_id !== candidate.request_id) throw new Error('decision_hub_synthesis_binding_mismatch')
  const sourceCandidate = normalized(call, normalize)
  if (!sourceCandidate || canonical(sourceCandidate) !== canonical(candidate)) throw new Error('decision_hub_synthesis_call_candidate_mismatch')
  const trusted = trustedSynthesisEvidence(context)
  assertRefs(candidate, trusted.ids)
  if (candidate.horizons.length) assertHorizonTimes(context, candidate, call)
  const binding = context.binding, allowed = new Set(trusted.ids)
  if (candidate.causal_case === null) {
    const candidateJson = JSON.stringify(candidate)
    return { schema_version: 'decision-hub-final-review-gate.v1', status: 'unreviewed', reason: 'no_causal_candidate',
      binding: Object.freeze({ ...binding }), candidate_json: candidateJson, candidate_sha256: hash(candidateJson),
      review_receipt_hash: null, review_call_id: null }
  }
  if (candidate.horizons.length !== 3 || candidate.horizons.some((item, index) => item.horizon !== ['30m', '24h', '72h'][index])) {
    throw new Error('decision_hub_review_complete_candidate_required')
  }
  const freeze = qualifiedFrozenCandidate(context, window, trusted.ids, binding, call)
  const frozenChanged = freeze !== null && canonical(freeze.candidate) !== canonical(candidate)
  const matched = (scope: readonly SessionEventLike[], frozen: Freeze | null, scopeBinding: CancellationBinding) => frozen === null ? [] : scope
    .filter(event => event.type === 'tool/call' && callIdentity(event)?.name === 'subagent_reviewer')
    .flatMap(event => { const receipt = reviewerMatched(scope, event, frozen, candidate, scopeBinding, allowed); return receipt ? [{ event, receipt }] : [] })
  let matching = matched(window, freeze, binding), continuationChanged = false
  if (binding.generation === 2 && matching.length === 0) {
    const previousBinding = { ...binding, generation: 1, ...deterministicIds(binding.runId, binding.requestHash, 1) }
    const previousPrompt = prompts.at(-2)
    if (previousPrompt && rpc(previousPrompt) === previousBinding.requestId) {
      const previous = events.filter(event => event.seq > previousPrompt.seq && event.seq < latest.seq)
      const previousFreeze = qualifiedFrozenCandidate(context, previous, trusted.ids, previousBinding, call)
      const original = previous.filter(event => {
        if (event.type !== 'tool/call' || callIdentity(event)?.name !== 'decision_hub_synthesis_submit') return false
        const value = normalized(event, normalize)
        return value !== null && successfulFreeze(previous, event, previousBinding, value)
      }).at(-1)
      const originalCandidate = original ? normalized(original, normalize) : null
      if (previousFreeze && original && originalCandidate && successfulFreeze(previous, original, previousBinding, originalCandidate)
        && canonical(previousFreeze.candidate) === canonical(originalCandidate) && canonical(originalCandidate) === canonical(candidate)) matching = matched(previous, previousFreeze, previousBinding)
      else continuationChanged = true
    } else continuationChanged = true
  }
  const chosen = !frozenChanged && !continuationChanged ? matching.at(-1) : undefined
  const candidateJson = JSON.stringify(candidate)
  const metadata = (reason: FinalReviewGateMetadata['reason']): FinalReviewGateMetadata => ({
    schema_version: 'decision-hub-final-review-gate.v1', status: chosen ? 'matched' : 'unreviewed', reason,
    binding: Object.freeze({ ...binding }), candidate_json: candidateJson, candidate_sha256: hash(candidateJson),
    review_receipt_hash: chosen ? hash(canonical(chosen.receipt)) : null, review_call_id: chosen ? callIdentity(chosen.event)!.id : null,
  })
  if (frozenChanged) return metadata('frozen_candidate_changed')
  if (continuationChanged) return metadata('continuation_candidate_changed')
  if (chosen) return metadata('exact_target')
  if (events.some(event => event.seq < call.seq && event.type === 'tool/call' && callIdentity(event)?.name === 'subagent_reviewer' && reviewerAttemptSpent(context, event)) || binding.generation !== 1) return metadata('review_attempt_used')
  const subagents = events.filter(event => event.seq < call.seq && event.type === 'tool/call'
    && (['subagent', 'dsh.internal.subagent'].includes(callIdentity(event)?.name ?? '')
      || (callIdentity(event)?.name === 'subagent_reviewer' && reviewerAttemptSpent(context, event)))).length
  if (subagents >= context.request.execution_budget.max_subagents) return metadata('subagent_budget_exhausted')
  if (freeze) return metadata('review_instruction_exhausted')
  throw new Error(REQUIRED)
}

