import { z } from 'zod'
import {
  type DecisionModelAssumptionV1, type DecisionReviewOriginalsV1, type PerpetualSynthesisDraftV1,
  type ResearchDecisionSynthesisV2,
} from '@decision-hub/contracts-ts'
import { decisionPositiveDecimalV2Schema, decisionSourceRefV1Schema, decisionUtcTimestampV2Schema } from '../../../../packages/contracts_ts/src/generated/r2.js'
import { bodyHash, canonicalJson } from './perpetual-synthesis-protocol.js'

const text = z.string().min(1).refine(value => value.trim().length > 0)
const priceType = z.enum(['trade', 'mark', 'index'])
const reference = decisionSourceRefV1Schema
const declarationSchema = z.object({
  schema_version: z.literal('perpetual-protection-declaration.v1'),
  candidate_id: text, instrument_id: text, instrument_ref: reference,
  reference: z.object({
    price_type: priceType, evidence_ref: reference, value: decisionPositiveDecimalV2Schema,
    provider_observed_at: decisionUtcTimestampV2Schema, received_at: decisionUtcTimestampV2Schema,
    declared_max_age_seconds: z.number().int().positive().safe(), age_rationale: text,
  }).strict(),
  stop_loss: decisionPositiveDecimalV2Schema, take_profit: decisionPositiveDecimalV2Schema,
  distances: z.object({
    stop_loss_fraction: decisionPositiveDecimalV2Schema, take_profit_fraction: decisionPositiveDecimalV2Schema,
    rationale: text, basis_refs: z.array(reference).min(1).max(128),
  }).strict(),
  narrative: text,
}).strict()
const policySchema = z.object({
  schema_version: z.literal('perpetual-protection-prepare-policy.v1'),
  scope: z.literal('ordinary_open'), declaration_codec: z.literal('perpetual-protection-declaration.v1'),
  instrument_id: text, instrument_ref: reference, task_target_ref: reference,
  permitted_reference_price_types: z.array(priceType).min(1).max(3)
    .refine(values => new Set(values).size === values.length),
}).strict()
type ProtectionPolicy = z.infer<typeof policySchema>
export type ProtectionDeclaration = z.infer<typeof declarationSchema>
type Binding = Pick<ResearchDecisionSynthesisV2['candidate_set'], 'context' | 'candidate_target_ref'>
type Input = { draft: PerpetualSynthesisDraftV1; catalog: DecisionReviewOriginalsV1; binding: Binding }

function reject(code: string, candidateId: string, path: (string | number)[], field: string, detail: string): never {
  throw new z.ZodError([{ code: z.ZodIssueCode.custom, path,
    message: 'decision_hub_preparation_protection_' + code + ': candidate_id=' + candidateId
      + '; field_path=' + field + '; ' + detail }])
}

/** Parse an authored declaration only; this grants no price, clock or economic qualification. */
export function parseProtectionDeclaration(statement: string): ProtectionDeclaration {
  if (Array.from(statement).length > 8000) throw new Error('protection_statement_too_long')
  const body: unknown = JSON.parse(statement)
  if (canonicalJson(body) !== statement) throw new Error('protection_statement_not_canonical')
  return declarationSchema.parse(body)
}

function frozenPolicy(input: Pick<Input, 'catalog' | 'binding'>): ProtectionPolicy | null {
  const rows = input.catalog.originals.filter(row => row.source_kind === 'server_material' && row.role === 'policies')
  if (rows.length !== 1) return null // The unchanged catalog validator owns legacy missing/duplicate roles.
  const row = rows[0]!, policies: unknown = JSON.parse(row.body_json)
  if (!policies || typeof policies !== 'object' || !Object.hasOwn(policies, 'prepare_protection_policy')) return null
  const fail = (detail: string): never => reject('policy_invalid', '*', ['draft'], 'policies.prepare_protection_policy', detail)
  if (canonicalJson(policies) !== row.body_json || bodyHash(policies) !== row.source_ref.hash) fail('冻结策略原件身份不匹配。')
  const entry = (policies as Record<string, unknown>).prepare_protection_policy
  const parsed = z.object({ body: policySchema, ref: reference }).strict().safeParse(entry)
  if (!parsed.success) return fail('冻结策略结构或版本不支持。')
  const { body, ref } = parsed.data
  if (ref.ref !== 'decision-policy:prepare_protection_policy.v1' || ref.hash !== bodyHash(body)
    || body.instrument_id !== input.binding.context.instrument_id
    || canonicalJson(body.instrument_ref) !== canonicalJson(input.binding.context.instrument_ref)
    || canonicalJson(body.task_target_ref) !== canonicalJson(input.binding.candidate_target_ref)) fail('冻结策略与当前合约或研究目标绑定不匹配。')
  return body
}

/** Legacy full packets have no authored draft witness; only protected opens must prepare. */
export function assertProtectionLegacySubmissionAllowed(
  input: { catalog?: DecisionReviewOriginalsV1; binding?: Binding }, candidate: ResearchDecisionSynthesisV2,
): void {
  if (!candidate.candidate_set.candidates.some(row => row.action === 'open')) return
  if (!input.catalog || !input.binding) return // Existing admission owns missing trusted context.
  if (frozenPolicy({ catalog: input.catalog, binding: input.binding }) !== null) {
    throw new Error('decision_hub_perpetual_protection_prepare_required')
  }
}

function originalResolver(catalog: DecisionReviewOriginalsV1) {
  const direct = new Map(catalog.originals.map(row => [canonicalJson(row.source_ref), row.body_json]))
  const aliases = new Map<string, string | null>()
  for (const row of catalog.originals) {
    if (!row.original_ref) continue
    const key = canonicalJson(row.original_ref)
    if (aliases.has(key) && aliases.get(key) !== row.body_json) aliases.set(key, null)
    else if (!aliases.has(key)) aliases.set(key, row.body_json)
  }
  return (ref: z.infer<typeof reference>): 'available' | 'ambiguous' | 'unavailable' => {
    const key = canonicalJson(ref)
    if (direct.has(key)) return 'available'
    return !aliases.has(key) ? 'unavailable' : aliases.get(key) === null ? 'ambiguous' : 'available'
  }
}

function candidateDeclaration(input: Input, index: number) {
  const candidate = input.draft.candidates[index]!, path: (string | number)[] = ['draft', 'candidates', index, 'exit_ref']
  const exit = candidate.exit_ref
  if (exit === null || !('local_id' in exit)) reject('declaration_missing', candidate.candidate_id, path, 'exit_ref', 'open候选需要本地exit_policy结构声明。')
  const assumptionIndex = input.draft.assumptions.findIndex(row => row.assumption_id === exit.local_id)
  const assumption = input.draft.assumptions[assumptionIndex]
  if (!assumption || assumption.role !== 'exit_policy') reject('declaration_missing', candidate.candidate_id, path, 'exit_ref', '找不到对应exit_policy声明。')
  const statementPath: (string | number)[] = ['draft', 'assumptions', assumptionIndex, 'statement']
  let declaration: ProtectionDeclaration
  try { declaration = parseProtectionDeclaration(assumption.statement) }
  catch (error) {
    const field = error instanceof z.ZodError ? error.issues[0]?.path.join('.') || 'statement' : 'statement'
    reject('declaration_invalid', candidate.candidate_id, statementPath, field, '保护声明须为完整的perpetual-protection-declaration.v1规范JSON；缺项或类型错误需由作者修订。')
  }
  return { candidate, assumption, declaration, statementPath }
}

function validateReferences(declaration: ProtectionDeclaration, assumption: DecisionModelAssumptionV1,
  resolve: ReturnType<typeof originalResolver>, candidateId: string, path: (string | number)[]) {
  const declared = new Set(assumption.evidence_refs.map(canonicalJson))
  const refs = [{ ref: declaration.instrument_ref, field: 'instrument_ref' },
    { ref: declaration.reference.evidence_ref, field: 'reference.evidence_ref' },
    ...declaration.distances.basis_refs.map((ref, index) => ({ ref, field: 'distances.basis_refs.' + index }))]
  for (const value of refs) {
    const available = resolve(value.ref)
    if (available !== 'available') reject('reference_' + available, candidateId, path, value.field, '引用须精确匹配已有已准入原件，歧义引用不能使用。')
    if (!declared.has(canonicalJson(value.ref))) reject('reference_not_declared', candidateId, path, value.field, '内层引用还须列入该assumption.evidence_refs。')
  }
}

/** The authenticated caller owns the Task/admission chain; model arguments cannot opt out. */
export function validateProtectionCompleteness(input: Input): void {
  const policy = frozenPolicy(input)
  if (policy === null) return
  const resolve = originalResolver(input.catalog)
  input.draft.candidates.forEach((candidate, index) => {
    if (candidate.action !== 'open') return
    const value = candidateDeclaration(input, index), { declaration, statementPath } = value
    if (declaration.candidate_id !== candidate.candidate_id) reject('candidate_mismatch', candidate.candidate_id, statementPath, 'candidate_id', '声明必须对应当前候选。')
    if (declaration.instrument_id !== policy.instrument_id || canonicalJson(declaration.instrument_ref) !== canonicalJson(policy.instrument_ref)) reject('instrument_mismatch', candidate.candidate_id, statementPath, 'instrument_id/instrument_ref', '声明必须对应冻结合约。')
    if (!policy.permitted_reference_price_types.includes(declaration.reference.price_type)) reject('price_type_mismatch', candidate.candidate_id, statementPath, 'reference.price_type', '声明价格类型不属于当前冻结策略许可集合。')
    validateReferences(declaration, value.assumption, resolve, candidate.candidate_id, statementPath)
  })
}
