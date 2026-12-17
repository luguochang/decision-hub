import { createHash, randomUUID } from 'node:crypto'
import {
  researchProviderInputSubmitSchema,
  researchProviderToolEmissionSubmitSchema,
  researchProviderFinishSubmitSchema,
  type DshModelDispatchBinding,
  type ResearchProviderInputRecorded,
  type ResearchProviderToolEmissionRecorded,
  type ResearchProviderToolEmissionSubmit,
} from '@decision-hub/contracts-ts'
import type { ModelDispatchOptions } from './dsh-public.js'
import type { HostScope } from './harness-execution.js'
import { HubClientError, type HubClient } from './hub-client.js'
import { modelBindingErrorCode } from './model-errors.js'
import type { SynthesisReviewContext } from '../final-review-gate.js'
import type { CancellationBinding } from './command-cancellation.js'

export type ProviderInputHub = Pick<HubClient, 'recordProviderInput' | 'recordProviderToolEmission' | 'recordProviderFinish'>
export type ProviderInputReader = Pick<HubClient, 'providerToolEmission' | 'linkBySession'>
const readers = new WeakMap<object, ProviderInputReader>()
const previous = new WeakMap<ProviderInputHub, Map<string, { output_id: string; payload_hash: string }>>()
const MAX_INPUT_BYTES = 1_000_000
const MAX_FINISH_BYTES = 64_000
const MAX_USAGE_CHUNKS = 16
const MAX_EMISSIONS = 128
const RECEIPT_IO_CAP_MS = 30_000
const FINISH_RECEIPT_IO_CAP_MS = 60_000

function receiptBudget(deadlineMs: number, phase: 'input' | 'emission' | 'finish', remainingMs?: number): number {
  const cap = phase === 'finish' ? FINISH_RECEIPT_IO_CAP_MS : RECEIPT_IO_CAP_MS
  const budget = Math.floor(Math.min(cap, remainingMs ?? cap, deadlineMs - Date.now()))
  if (!Number.isSafeInteger(budget) || budget < 1) {
    throw new HubClientError(`dsh_provider_${phase}_deadline_elapsed`, false)
  }
  return budget
}

function runDeadline(value: string | null | undefined): number {
  if (typeof value !== 'string' || !/(?:Z|[+-]\d{2}:\d{2})$/.test(value) || !Number.isFinite(Date.parse(value))) {
    throw new HubClientError('dsh_provider_run_deadline_unavailable', false)
  }
  return Date.parse(value)
}
const sha = (value: string) => createHash('sha256').update(value, 'utf8').digest('hex')

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Matches the Hub's lossless canonical JSON; undefined/nonfinite are refused. */
export function providerCanonicalJson(value: unknown): string {
  return canonical(value, new Set(), 0)
}
function canonical(value: unknown, visited: Set<object>, depth: number): string {
  if (depth > 256) throw new HubClientError('dsh_provider_json_invalid', false)
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return JSON.stringify(value)
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || (Number.isInteger(value) && !Number.isSafeInteger(value))) throw new HubClientError('dsh_provider_json_invalid', false)
    return JSON.stringify(value)
  }
  if (Array.isArray(value) || (record(value) && Object.getPrototypeOf(value) === Object.prototype)) {
    if (visited.has(value)) throw new HubClientError('dsh_provider_json_invalid', false)
    visited.add(value)
    try {
      if (Array.isArray(value)) return `[${value.map(item => canonical(item, visited, depth + 1)).join(',')}]`
      return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${canonical(value[key], visited, depth + 1)}`).join(',')}}`
    } finally { visited.delete(value) }
  }
  throw new HubClientError('dsh_provider_json_invalid', false)
}

export function registerProviderInputReader(root: object, reader: ProviderInputReader): () => void {
  if (readers.has(root)) throw new HubClientError('dsh_provider_reader_conflict', false)
  readers.set(root, reader)
  return () => { if (readers.get(root) === reader) readers.delete(root) }
}

/** Read server-owned protocol selection; no failed lookup may guess live/Harness. */
export async function readProviderReceiptMode(
  root: object, binding: CancellationBinding, signal: AbortSignal,
): Promise<'independent-review-receipt.v1' | 'independent-review-receipt.v2'> {
  const reader = readers.get(root)
  if (!reader) throw new HubClientError('dsh_provider_reader_unavailable', false)
  signal.throwIfAborted()
  const link = await reader.linkBySession(binding.sessionId, signal)
  signal.throwIfAborted()
  if (link.run_id !== binding.runId || link.generation !== binding.generation
    || link.dsh_session_id !== binding.sessionId || link.request_hash !== binding.requestHash) {
    throw new HubClientError('dsh_provider_emission_identity_mismatch', false)
  }
  return link.harness_required === true ? 'independent-review-receipt.v1' : 'independent-review-receipt.v2'
}

export async function verifySynthesisProviderInput(
  root: object, context: SynthesisReviewContext, executionSessionId: string,
  callId: string, actualArguments: unknown, signal: AbortSignal,
): Promise<ResearchProviderToolEmissionRecorded | null> {
  const reader = readers.get(root)
  if (!reader) throw new HubClientError('dsh_provider_reader_unavailable', false)
  const binding = context.binding
  if (executionSessionId !== binding.sessionId) throw new HubClientError('dsh_provider_synthesis_root_required', false)
  // Harness uses its existing authenticated consumption protocol. A missing
  // ordinary emission is never sufficient to infer Harness authorization.
  if (await readProviderReceiptMode(root, binding, signal) === 'independent-review-receipt.v1') return null
  const proof = await reader.providerToolEmission(binding.runId, binding.generation, executionSessionId, callId, signal)
  signal.throwIfAborted()
  if (proof.run_id !== binding.runId || proof.generation !== binding.generation
    || proof.root_session_id !== binding.sessionId || proof.execution_session_id !== executionSessionId
    || proof.call_id !== callId || proof.tool_name !== 'decision_hub_synthesis_submit'
    || proof.arguments_hash !== sha(providerCanonicalJson(actualArguments))
    // Candidate identity uses the server's real typed DTO codec, including
    // datetime/float representations. The Kernel binds it to its own witness.
    || proof.candidate_hash === null) {
    throw new HubClientError('dsh_provider_emission_identity_mismatch', false)
  }
  return proof
}

type InputIdentity = Pick<DshModelDispatchBinding, 'run_id' | 'generation' | 'request_hash' | 'plugin_build_hash'> & {
  root_session_id: string; execution_session_id: string; dispatch_id: string
}

/** Records actual GenerateOptions bytes. This is not a Provider wire/comprehension claim. */
export async function prepareProviderInput(
  hub: ProviderInputHub, binding: DshModelDispatchBinding, options: ModelDispatchOptions,
  scope: HostScope, signal: AbortSignal | undefined, timeoutMs: number,
  runDeadlineAt: string | null | undefined,
) {
  if (!options.sessionId || !Array.isArray(options.messages)) throw new HubClientError('dsh_provider_input_unavailable', false)
  const body = { messages: options.messages, system: options.system ?? null, tools: options.tools ?? [] }
  // Ensure the real values are lossless JSON before JSON.stringify can drop one.
  providerCanonicalJson(body)
  const inputJson = JSON.stringify(body)
  if (Buffer.byteLength(inputJson, 'utf8') > MAX_INPUT_BYTES) throw new HubClientError('dsh_provider_input_oversize', false)
  const identity: InputIdentity = {
    run_id: binding.run_id, generation: binding.generation, request_hash: binding.request_hash,
    plugin_build_hash: binding.plugin_build_hash, root_session_id: binding.dsh_session_id,
    execution_session_id: options.sessionId, dispatch_id: randomUUID(),
  }
  let prior = previous.get(hub)
  if (!prior) { prior = new Map(); previous.set(hub, prior) }
  const key = `${binding.run_id}:${binding.generation}:${options.sessionId}`
  const submission = researchProviderInputSubmitSchema.parse({
    schema_version: 'research-provider-input-submit.v1', ...identity,
    parent_session_id: binding.parent_session_id ?? null,
    provider: binding.provider, model: binding.model, reasoning_effort: binding.reasoning_effort ?? null,
    temperature: binding.temperature ?? null, max_tokens: binding.max_tokens ?? null,
    stop_sequences_hash: binding.stop_sequences_hash ?? null,
    input_json: inputJson, input_hash: sha(inputJson), previous_input_ref: prior.get(key) ?? null, host_scope: scope,
  })
  const runDeadlineMs = runDeadline(runDeadlineAt)
  const receipt = await hub.recordProviderInput(submission, signal, receiptBudget(runDeadlineMs, 'input', timeoutMs))
  if (receipt.dispatch_id !== identity.dispatch_id || receipt.input_hash !== submission.input_hash) {
    throw new HubClientError('dsh_provider_input_receipt_mismatch', false)
  }
  prior.set(key, { output_id: receipt.reference.output_id, payload_hash: receipt.reference.payload_hash })
  if (prior.size > 256) prior.delete(prior.keys().next().value!)
  return { identity, receipt, inputJson, runDeadlineMs }
}

export function providerToolEmission(
  identity: InputIdentity, receipt: ResearchProviderInputRecorded, chunk: unknown,
): ResearchProviderToolEmissionSubmit | null {
  if (!record(chunk) || chunk.type !== 'block-end') return null
  const block = chunk.block
  if (!record(block) || block.type !== 'tool-call') return null
  if (typeof block.id !== 'string' || !block.id || typeof block.name !== 'string' || !block.name
    || typeof block.arguments !== 'string' || !Number.isSafeInteger(chunk.index) || Number(chunk.index) < 0) {
    throw new HubClientError('dsh_provider_tool_block_invalid', false)
  }
  if (Buffer.byteLength(block.arguments, 'utf8') > MAX_INPUT_BYTES) throw new HubClientError('dsh_provider_tool_block_invalid', false)
  let parsed: unknown
  try { parsed = JSON.parse(block.arguments) } catch { throw new HubClientError('dsh_provider_json_invalid', false) }
  return researchProviderToolEmissionSubmitSchema.parse({
    schema_version: 'research-provider-tool-emission-submit.v1', ...identity,
    input_ref: { output_id: receipt.reference.output_id, payload_hash: receipt.reference.payload_hash },
    call_id: block.id, tool_name: block.name, raw_arguments_json: block.arguments,
    raw_arguments_hash: sha(block.arguments), arguments_hash: sha(providerCanonicalJson(parsed)), block_index: chunk.index,
  })
}

/** No output prose/reasoning or private replay state is archived by this wrapper. */
export async function* recordedProviderStream(
  options: ModelDispatchOptions, next: () => AsyncIterable<unknown>, hub: ProviderInputHub,
  prepared: Awaited<ReturnType<typeof prepareProviderInput>>,
): AsyncIterable<unknown> {
  const usage: unknown[] = []
  let finish: Record<string, unknown> | null = null
  let status: 'completed' | 'error' | 'cancelled' | 'interrupted' = 'interrupted'
  let errorCode: string | null = 'dsh_provider_finish_missing'
  let emissions = 0
  let failure: unknown
  let finishRecorded = false
  let finishAttempted = false
  async function saveFinish() {
    const raw = JSON.stringify({ finish, usage_chunks: usage })
    if (Buffer.byteLength(raw, 'utf8') > MAX_FINISH_BYTES) throw new HubClientError('dsh_provider_finish_oversize', false)
    const submission = researchProviderFinishSubmitSchema.parse({
      schema_version: 'research-provider-finish-submit.v1', ...prepared.identity,
      input_ref: { output_id: prepared.receipt.reference.output_id, payload_hash: prepared.receipt.reference.payload_hash },
      status, finish_json: raw, finish_hash: sha(raw), error_code: errorCode,
    })
    // Independent bounded callback also works after the caller is cancelled.
    finishAttempted = true
    const saved = await hub.recordProviderFinish(submission, undefined, receiptBudget(prepared.runDeadlineMs, 'finish'))
    if (saved.dispatch_id !== submission.dispatch_id || saved.finish_hash !== submission.finish_hash
      || saved.status !== submission.status || saved.input_ref.output_id !== submission.input_ref.output_id
      || saved.input_ref.payload_hash !== submission.input_ref.payload_hash) {
      throw new HubClientError('dsh_provider_finish_receipt_mismatch', false)
    }
    finishRecorded = true
  }
  try {
    for await (const chunk of next()) {
      options.signal?.throwIfAborted()
      if (finish !== null) throw new HubClientError('dsh_provider_stream_after_finish', false)
      const emission = providerToolEmission(prepared.identity, prepared.receipt, chunk)
      if (emission) {
        if (++emissions > MAX_EMISSIONS) throw new HubClientError('dsh_provider_emission_limit', false)
        const saved = await hub.recordProviderToolEmission(emission, options.signal, receiptBudget(prepared.runDeadlineMs, 'emission'))
        if (saved.run_id !== emission.run_id || saved.generation !== emission.generation
          || saved.root_session_id !== emission.root_session_id || saved.execution_session_id !== emission.execution_session_id
          || saved.tool_name !== emission.tool_name || saved.dispatch_id !== emission.dispatch_id || saved.call_id !== emission.call_id
          || saved.arguments_hash !== emission.arguments_hash || saved.raw_arguments_hash !== emission.raw_arguments_hash
          || saved.input_ref.output_id !== emission.input_ref.output_id || saved.input_ref.payload_hash !== emission.input_ref.payload_hash) {
          throw new HubClientError('dsh_provider_emission_receipt_mismatch', false)
        }
      }
      if (record(chunk) && chunk.type === 'usage') {
        if (usage.length >= MAX_USAGE_CHUNKS) throw new HubClientError('dsh_provider_usage_limit', false)
        usage.push({ type: 'usage', usage: chunk.usage })
      }
      if (record(chunk) && chunk.type === 'finish') {
        finish = { type: 'finish', reason: chunk.reason }
        const kind = record(chunk.reason) ? chunk.reason.kind : null
        if (!['stop', 'tool-calls', 'max-tokens', 'aborted', 'error'].includes(String(kind))) {
          throw new HubClientError('dsh_provider_finish_invalid', false)
        }
        status = kind === 'aborted' ? 'cancelled' : kind === 'error' ? 'error' : 'completed'
        errorCode = status === 'completed' ? null : status === 'cancelled' ? 'dsh_provider_cancelled' : 'dsh_provider_failed'
        await saveFinish()
      }
      yield chunk
    }
    if (!finish) throw new HubClientError('dsh_provider_finish_missing', false)
  } catch (error) {
    status = options.signal?.aborted ? 'cancelled'
      : error instanceof HubClientError && error.code === 'dsh_provider_finish_missing' ? 'interrupted' : 'error'
    failure = status === 'cancelled' ? new HubClientError('dsh_provider_cancelled', false) : error
    errorCode = error instanceof HubClientError && modelBindingErrorCode(error.code) ? error.code
      : status === 'cancelled' ? 'dsh_provider_cancelled' : 'dsh_provider_stream_failed'
  } finally {
    // An aborted caller signal cannot erase already delegated work. Independent
    // finite callback lifetime records cancellation without starting a new model.
    try {
      if (!finishRecorded && !finishAttempted) await saveFinish()
    } catch (error) { failure ??= error instanceof HubClientError ? error : new HubClientError('dsh_provider_finish_unavailable', false) }
  }
  if (failure !== undefined) throw failure
}
