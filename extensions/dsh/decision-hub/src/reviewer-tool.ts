import { createHash, randomUUID } from 'node:crypto'
import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import { defineTool, type ToolDefinition } from '@deepseek-ai/dsh-tools'
import { finalAssistantOutput, type SubagentProvider, type SubagentResult, type SubagentRun, type SubagentStartRequest } from '@deepseek-ai/dsh-subagent'
import type { JsonValue } from '@deepseek-ai/dsh-util-values'
import { frozenReviewResultSchema, readQualifiedReviewerContext, validateFrozenReviewerOutput } from './final-review-gate.js'
import { buildFrozenReviewerPrompt } from './frozen-review-prompt.js'
import { readProviderReceiptMode } from './host/provider-input.js'

export const name = 'decision-hub-frozen-reviewer-tool'
export const inject = ['tools', 'subagents']
export const REVIEWER_TOOL_NAME = 'subagent_reviewer'
export const MAX_FROZEN_REVIEW_RESULT_BYTES = 1_000_000
export const RESERVED_REVIEW_OUTPUT_BYTES = 131_072

export interface Config {
  readonly provider: string
  readonly toolName: typeof REVIEWER_TOOL_NAME
  readonly backgroundMode: 'one-shot'
  readonly persona: string
  readonly toolFilter: { readonly allow: string[] }
  readonly maxDepth: 1
  readonly reviewReceiptVersion?: 'independent-review-receipt.v1' | 'independent-review-receipt.v2'
}
export const Config: z<Config> = z.object({
  provider: z.string().required(),
  toolName: z.const(REVIEWER_TOOL_NAME).required(),
  backgroundMode: z.const('one-shot').required(),
  persona: z.string().required(),
  toolFilter: z.object({ allow: z.array(z.string()).required() }).required(),
  maxDepth: z.const(1).required(),
  reviewReceiptVersion: z.union([z.const('independent-review-receipt.v1'), z.const('independent-review-receipt.v2')]),
})

type QualifiedContext = Awaited<ReturnType<typeof readQualifiedReviewerContext>>
export interface ReviewerToolServices {
  readonly readQualified: typeof readQualifiedReviewerContext
  readonly root: object
  readonly receiptMode?: typeof readProviderReceiptMode
  start(provider: string, request: SubagentStartRequest): Promise<SubagentRun>
}
type ForegroundResult = {
  readonly kind: 'foreground'
  readonly runId: SubagentRun['id']
  readonly output: JsonValue[]
}
export type FrozenReviewResult = {
  readonly schema_version: 'decision-hub-frozen-review-result.v1' | 'decision-hub-frozen-review-result.v2'
  readonly binding: QualifiedContext['context']['binding']
  readonly freeze_call_id: string
  readonly freeze_seq: number
  readonly candidate_json: string
  readonly candidate_sha256: string
  readonly expected_target_claim: string
  readonly actual_prompt: string
  readonly actual_prompt_sha256: string
  readonly child_session_id: string
  readonly original_output: ForegroundResult
  readonly schema_repair?: {
    readonly schema_version: 'decision-hub-review-schema-repair.v1'
    readonly attempt: 1
    readonly child_parent_session_id: string
    readonly invalid_output_json: string
    readonly invalid_output_sha256: string
    readonly validation_errors: string[]
    readonly repair_prompt: string
    readonly repair_prompt_sha256: string
    readonly event_start_seq: number
    readonly event_end_seq: number
    readonly events_json: string
    readonly events_sha256: string
  } | null
}

function assertConfig(config: Config): void {
  if (config.provider !== 'spawn' || config.toolName !== REVIEWER_TOOL_NAME
    || config.backgroundMode !== 'one-shot' || config.maxDepth !== 1
    || !config.persona.trim() || config.toolFilter.allow.length !== 0
    || Object.keys(config.toolFilter).some(key => key !== 'allow')
    || (config.reviewReceiptVersion !== undefined && !['independent-review-receipt.v1', 'independent-review-receipt.v2'].includes(config.reviewReceiptVersion))) {
    throw new Error('decision_hub_reviewer_configuration_invalid')
  }
}

/** Retain official foreground collection and mandatory disposal semantics. */
async function readForegroundRun(run: SubagentRun): Promise<ForegroundResult> {
  const [execution] = await Promise.allSettled([run.result.then((result): ForegroundResult => {
    if (result.stopReason !== 'completed') {
      const reasons: Partial<Record<SubagentResult['stopReason'], string>> = {
        aborted: 'subagent run was cancelled', error: 'subagent run failed',
        'max-tokens': 'subagent run hit its token limit before finishing',
        refusal: 'subagent declined the task',
      }
      const headline = reasons[result.stopReason] ?? `subagent run ended abnormally (${String(result.stopReason)})`
      const diagnostic = result.diagnostic === undefined ? '' : `\nDiagnostic: ${result.diagnostic}`
      const partial = result.output.filter(block => block.type === 'text').map(block => block.text).join('')
      throw new Error(headline + diagnostic + (partial ? `\nPartial output before the run ended:\n${partial}` : ''))
    }
    // The public ContentBlock interface is merge-extensible. Its validated
    // data crosses the same registry-owned lossless JsonValue boundary as upstream.
    return { kind: 'foreground', runId: run.id, output: result.output as unknown as JsonValue[] }
  })])
  if (execution.status === 'rejected') throw execution.reason
  return execution.value
}

const sha = (text: string) => createHash('sha256').update(text, 'utf8').digest('hex')

/** The public local Agent permits a follow-up; never mint another child. */
async function repairSameReviewer(run: SubagentRun, first: ForegroundResult, qualified: QualifiedContext,
  errors: readonly string[], signal: AbortSignal): Promise<{ output: ForegroundResult; repair: NonNullable<FrozenReviewResult['schema_repair']> }> {
  const child = run.localAgent
  if (!child || child.id !== run.id || child.status !== 'idle'
    || child.session.header.parentSession !== qualified.context.binding.sessionId) {
    throw new Error('decision_hub_reviewer_repair_child_identity_invalid')
  }
  signal.throwIfAborted()
  const prompt = [
    'Your previous output failed the frozen independent-review-receipt.v2 contract.',
    'Make one correction of the schema and reference errors below. Reassess your own finding when required; do not delete a real risk to obtain acceptance.',
    'blocking_scope allows only direction|path_risk|execution|report. Monitor impact is retained separately in effect_on_monitor; do not invent a replacement blocking scope.',
    'Preserve the exact frozen target_claim, candidate, supplied Evidence IDs and actual unresolved findings. Return only one valid receipt JSON object.',
    'This is the only schema correction in this same child. Do not fetch, delegate or change the candidate.',
    `VALIDATION_ERRORS_JSON=${JSON.stringify(errors)}`,
  ].join('\n')
  const boundary = child.session.events.length
  const abort = () => child.cancel({ kind: 'parent' })
  signal.addEventListener('abort', abort, { once: true })
  try {
    signal.throwIfAborted()
    // Equivalent to the SDK createUserMessage contract: a fresh identified,
    // detached and frozen ordinary user message (no new runtime dependency).
    const content = Object.freeze([Object.freeze({ type: 'text' as const, text: prompt })])
    child.followup(Object.freeze({ id: randomUUID(), role: 'user', source: Object.freeze({ kind: 'user' }), content }) as Parameters<typeof child.followup>[0])
    await child.whenIdle()
    signal.throwIfAborted()
    if (child.id !== run.id || child.session.header.parentSession !== qualified.context.binding.sessionId || child.status !== 'idle') {
      throw new Error('decision_hub_reviewer_repair_child_identity_invalid')
    }
    const events = child.session.events.slice(boundary)
    const ends = events.filter(event => event.type === 'turn/end')
    if (ends.length !== 1 || ends[0]!.data.reason.kind !== 'completed') throw new Error('decision_hub_reviewer_repair_not_completed')
    const output: ForegroundResult = { kind: 'foreground', runId: run.id, output: (finalAssistantOutput(events) ?? []) as unknown as JsonValue[] }
    const checked = validateFrozenReviewerOutput(output.output, 'independent-review-receipt.v2', qualified.candidate.causal_case!.thesis, new Set(qualified.trusted_evidence_ids))
    if (!checked.receipt) throw new Error(`decision_hub_reviewer_schema_repair_invalid ${JSON.stringify(checked.errors)}`)
    const invalidJson = JSON.stringify(first), eventsJson = JSON.stringify(events)
    return { output, repair: { schema_version: 'decision-hub-review-schema-repair.v1', attempt: 1,
      child_parent_session_id: qualified.context.binding.sessionId, invalid_output_json: invalidJson,
      invalid_output_sha256: sha(invalidJson), validation_errors: [...errors], repair_prompt: prompt,
      repair_prompt_sha256: sha(prompt), event_start_seq: events[0]!.seq, event_end_seq: events.at(-1)!.seq,
      events_json: eventsJson, events_sha256: sha(eventsJson) } }
  } finally { signal.removeEventListener('abort', abort) }
}

export function createFrozenReviewerToolDefinition(config: Config, services: ReviewerToolServices): ToolDefinition {
  assertConfig(config)
  return defineTool({
    name: REVIEWER_TOOL_NAME,
    description: 'Use the single budgeted independent reviewer after the synthesis Tool freezes a valid complete candidate. '
      + 'The product supplies that exact candidate and admitted evidence to the foreground child; the prompt parameter cannot replace its target.',
    parameters: {
      description: { type: 'string', required: true, description: 'A short description for display.' },
      prompt: { type: 'string', required: true, description: 'Review request; the product supplies the authoritative frozen input.' },
      run_in_background: { type: 'boolean', description: 'Must be false. The sole reviewer is always foreground.' },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
    },
    finalizeContent(_exec, result) {
      if (result.isError) return undefined
      try {
        if (!frozenReviewResultSchema.safeParse(result.value).success) return undefined
        const text = JSON.stringify(result.value)
        if (Buffer.byteLength(text, 'utf8') > MAX_FROZEN_REVIEW_RESULT_BYTES) return undefined
        return [{ type: 'text', text }]
      } catch {
        return undefined
      }
    },
    // Exclusive dispatch lets the durable current call consume the one attempt.
    async execute(args, exec): Promise<FrozenReviewResult> {
      if (args.run_in_background === true) throw new Error('decision_hub_reviewer_foreground_required')
      if (exec.agent === undefined) throw new Error('decision_hub_reviewer_agent_required')
      exec.signal.throwIfAborted()
      const qualified = await services.readQualified(services.root, exec.agent, exec.callId, exec.signal)
      exec.signal.throwIfAborted()
      const receiptVersion = services.receiptMode === undefined
        ? config.reviewReceiptVersion ?? 'independent-review-receipt.v1'
        : await services.receiptMode(services.root, qualified.context.binding, exec.signal)
      exec.signal.throwIfAborted()
      const input = buildFrozenReviewerPrompt(qualified.candidate, qualified.evidence_digest, receiptVersion)
      if (input.candidate_json !== qualified.candidate_json || input.candidate_sha256 !== qualified.candidate_sha256) {
        throw new Error('decision_hub_reviewer_candidate_mismatch')
      }
      const prompt = input.prompt
      const fixed = {
        schema_version: 'decision-hub-frozen-review-result.v1' as const,
        binding: { ...qualified.context.binding },
        freeze_call_id: qualified.freeze_call_id,
        freeze_seq: qualified.freeze_seq,
        candidate_json: input.candidate_json,
        candidate_sha256: input.candidate_sha256,
        expected_target_claim: input.expected_target_claim,
        actual_prompt: prompt,
        actual_prompt_sha256: createHash('sha256').update(prompt, 'utf8').digest('hex'),
      }
      // The future native output is unknown. Reserve bounded transport space
      // before spending the sole attempt; reject any larger actual result too.
      const fixedBytes = Buffer.byteLength(JSON.stringify({ ...fixed, child_session_id: '',
        original_output: { kind: 'foreground', runId: '', output: [] } }), 'utf8')
      if (fixedBytes > MAX_FROZEN_REVIEW_RESULT_BYTES - RESERVED_REVIEW_OUTPUT_BYTES) {
        throw new Error('decision_hub_reviewer_fixed_envelope_oversized')
      }
      const run = await services.start(config.provider, {
        label: args.description,
        prompt: [{ type: 'text', text: prompt }],
        parent: exec.agent,
        persona: config.persona,
        toolFilter: { allow: [] },
        maxDepth: 1,
        signal: exec.signal,
      })
      try {
        let originalOutput = await readForegroundRun(run)
        exec.signal.throwIfAborted()
        let repair: FrozenReviewResult['schema_repair'] = null
        if (receiptVersion === 'independent-review-receipt.v2') {
          const checked = validateFrozenReviewerOutput(originalOutput.output, receiptVersion, input.expected_target_claim, new Set(qualified.trusted_evidence_ids))
          if (!checked.receipt) {
            const corrected = await repairSameReviewer(run, originalOutput, qualified, checked.errors, exec.signal)
            originalOutput = corrected.output; repair = corrected.repair
          }
        }
        const result: FrozenReviewResult = { ...fixed,
          ...(receiptVersion === 'independent-review-receipt.v2' ? { schema_version: 'decision-hub-frozen-review-result.v2' as const, schema_repair: repair } : {}),
          child_session_id: run.id, original_output: originalOutput }
        if (Buffer.byteLength(JSON.stringify(result), 'utf8') > MAX_FROZEN_REVIEW_RESULT_BYTES) throw new Error('decision_hub_reviewer_result_oversized')
        return result
      } finally { await run.dispose() }
    },
  })
}

/** Replace the preset's reviewer instance; never register a second same-name Tool. */
export function apply(ctx: Context, config: Config): void {
  assertConfig(config)
  let mounted: { provider: SubagentProvider; dispose: () => void } | undefined
  const mount = (provider: SubagentProvider): void => {
    if (!provider.capabilities.depthLimit || !provider.capabilities.toolFilter || !provider.capabilities.persona) {
      throw new Error('decision_hub_reviewer_provider_capability_missing')
    }
    const dispose = ctx.tools.register(createFrozenReviewerToolDefinition(config, {
      root: ctx.root,
      readQualified: readQualifiedReviewerContext,
      receiptMode: readProviderReceiptMode,
      start: (name, request) => {
        if (ctx.subagents.getProvider(name) !== provider) throw new Error('decision_hub_reviewer_provider_changed')
        return ctx.subagents.start(name, request)
      },
    }))
    mounted = { provider, dispose }
  }
  ctx.on('subagent/provider-added', provider => {
    if (provider.name === config.provider && mounted === undefined) mount(provider)
  })
  ctx.on('subagent/provider-removed', name => {
    if (name === config.provider && mounted !== undefined) {
      mounted.dispose()
      mounted = undefined
    }
  })
  const provider = ctx.subagents.getProvider(config.provider)
  if (provider !== undefined) mount(provider)
}
