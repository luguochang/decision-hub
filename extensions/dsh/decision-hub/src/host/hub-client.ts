import type {
  DshBusinessStatus,
  DshModelDispatchBinding,
  DshResearchIntake,
  DshRunSessionLinkView,
  DshSessionAccepted,
  DshSessionCompletion,
  DshSessionPrompt,
  DshSessionStatus,
  ResearchRunCommand,
  ResearchRunCommandResult,
  ResearchRunDetailView,
  ResearchRunQueued,
  ResearchInboxView,
  ResearchObservabilityView,
  ResearchValueEvaluation,
  ResearchProviderInputSubmit,
  ResearchProviderInputRecorded,
  ResearchProviderToolEmissionSubmit,
  ResearchProviderToolEmissionRecorded,
  ResearchProviderFinishSubmit,
  ResearchProviderFinishRecorded,
} from '@decision-hub/contracts-ts'
import {
  dshBusinessStatusSchema,
  dshModelDispatchBindingSchema,
  dshRunSessionLinkViewSchema,
  dshSessionPromptSchema,
  researchRunCommandResultSchema,
  researchRunDetailViewSchema,
  researchRunQueuedSchema,
  researchInboxViewSchema,
  researchObservabilityViewSchema,
  researchValueEvaluationSchema,
  researchProviderInputRecordedSchema,
  researchProviderToolEmissionRecordedSchema,
  researchProviderFinishRecordedSchema,
} from '@decision-hub/contracts-ts'
import { terminalAuthoritySchema, type TerminalAuthority } from './terminal-quiescence.js'
import { harnessExecutionViewSchema, witnessSummarySchema, type HostScope, type RootConsumption } from './harness-execution.js'
const harnessLinkSchema = dshRunSessionLinkViewSchema.extend({ harness_required: z.literal(true).optional() })

import { safeErrorMessage } from './redaction.js'
import { z } from 'zod'
import { MODEL_BINDING_ERRORS, modelBindingErrorCode } from './model-errors.js'
import { nativeCensusCanonical, type NativeConversationCensusV1 } from './native-conversation-census.js'
import { createHash } from 'node:crypto'

const nativeConversationCensusRecordedSchema = z.object({
  schema_version: z.literal('research-native-conversation-census-recorded.v1'),
  run_id: z.string().min(1), generation: z.number().int().min(1),
  census_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  reference: z.object({ output_id: z.string().min(1), run_id: z.string().min(1), role: z.string().min(1),
    schema_version: z.string().min(1), payload_hash: z.string().regex(/^[a-f0-9]{64}$/),
    recorded_at: z.string().datetime({ offset: true }) }).strict(),
  producer_authenticated: z.literal(true),
  proof_scope: z.literal('authenticated_host_lifecycle_native_snapshots'),
  model_understanding_verified: z.literal(false), budget_qualified: z.literal(false), financial_qualified: z.literal(false),
}).strict()

async function requestLifetime<T>(work: Promise<T>, signal: AbortSignal): Promise<T> {
  signal.throwIfAborted()
  let abort!: () => void
  const cancelled = new Promise<never>((_resolve, reject) => {
    abort = () => reject(signal.reason)
    signal.addEventListener('abort', abort, { once: true })
  })
  try { return await Promise.race([work, cancelled]) }
  finally { signal.removeEventListener('abort', abort) }
}

function researchEventHint(text: string): string | null {
  const normalized = text.normalize('NFKC').toLowerCase()
  const mentionsBtc = /\bbtc\b|比特币/u.test(normalized)
  const requestsSnapshot = /快照|snapshot/u.test(normalized)
  // Users do not need to know the internal "snapshot" label.  Current BTC
  // questions commonly name the market fields directly; treating those as a
  // snapshot keeps them out of the macro-event contract, whose hard event
  // offsets cannot be satisfied by a live quote.
  const requestsMarketState = /现货|永续|资金费|未平仓|持仓量|盘口|成交量|价格|基差|funding|open\s*interest|order\s*book|spot|perpetual|volume|price|basis/u.test(normalized)
  const requestsCurrent = /当前|实时|current|latest|live/u.test(normalized)
  return mentionsBtc && (requestsSnapshot || requestsMarketState) && requestsCurrent
    ? 'crypto_market_snapshot'
    : null
}

export class HubClientError extends Error {
  constructor(readonly code: string, readonly retryable: boolean, cause?: unknown) {
    super(code, { cause })
  }
}

/** Single read budget, independent from fast health/status and write callbacks. */
export function managedReadBudgetMs(deadlineAt?: string | null): number {
  if (deadlineAt == null) return 60_000 // Legacy callers retain their ABI.
  const remaining = Date.parse(deadlineAt) - Date.now()
  if (!Number.isFinite(remaining) || remaining < 1) throw new HubClientError('dsh_host_read_deadline_elapsed', false)
  return Math.min(60_000, remaining)
}

export function managedPreStepBudgetMs(modelStepTimeoutMs: number, deadlineAt?: string | null, legacyMs = 30_000): number {
  if (deadlineAt == null) return legacyMs
  const remaining = Date.parse(deadlineAt) - Date.now()
  if (!Number.isFinite(remaining) || remaining < 1 || !Number.isSafeInteger(modelStepTimeoutMs) || modelStepTimeoutMs < 1) {
    throw new HubClientError('dsh_host_read_deadline_elapsed', false)
  }
  return Math.min(modelStepTimeoutMs, remaining)
}

export function managedContextReadBudgetMs(deadlineAt?: string | null, outerRemainingMs?: number, legacyMs = 30_000): number {
  const budget = deadlineAt == null ? legacyMs : managedReadBudgetMs(deadlineAt)
  if (outerRemainingMs === undefined) return budget
  if (!Number.isFinite(outerRemainingMs) || outerRemainingMs < 1) throw new HubClientError('dsh_host_read_deadline_elapsed', false)
  return Math.min(budget, outerRemainingMs)
}

export interface HubClientOptions {
  baseUrl: string
  callbackKey: string
  timeoutMs: number
  attempts: number
  ownerId: string
  modelBindingTimeoutMs?: number
  managedReadDeadline?: (id: string) => string | null | undefined
  fetchImpl?: typeof fetch
}

export class HubClient {
  private readonly fetchImpl: typeof fetch
  constructor(private readonly options: HubClientOptions) {
    this.fetchImpl = options.fetchImpl ?? fetch
  }

  async readiness(): Promise<boolean> {
    try {
      const response = await this.request('/health/ready', { method: 'GET' }, 1)
      return response.ok
    } catch {
      return false
    }
  }

  async prompt(runId: string, generation: number, signal?: AbortSignal, deadlineAt?: string | null): Promise<DshSessionPrompt> {
    const response = await this.managedRead(`/v1/dsh/sessions/${encodeURIComponent(runId)}/prompt?generation=${generation}`, signal,
      deadlineAt ?? this.options.managedReadDeadline?.(runId))
    return dshSessionPromptSchema.parse(response)
  }

  async link(runId: string): Promise<DshRunSessionLinkView> {
    const response = await this.request(`/v1/dsh/sessions/${encodeURIComponent(runId)}`, { method: 'GET' })
    return dshRunSessionLinkViewSchema.parse(await this.json(response))
  }

  async linkBySession(sessionId: string, signal?: AbortSignal, deadlineAt?: string | null): Promise<DshRunSessionLinkView & { harness_required?: true }> {
    const response = await this.managedRead(`/v1/dsh/sessions/by-session/${encodeURIComponent(sessionId)}`, signal,
      deadlineAt ?? this.options.managedReadDeadline?.(sessionId))
    return harnessLinkSchema.parse(response)
  }

  private async managedRead(path: string, signal?: AbortSignal, deadlineAt?: string | null): Promise<unknown> {
    const budget = managedReadBudgetMs(deadlineAt)
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), budget)
    try {
      const response = await this.request(path, { method: 'GET' }, 1, [], {
        signal: signal ? AbortSignal.any([controller.signal, signal]) : controller.signal,
        timeoutMs: budget, timeoutCode: 'dsh_host_read_transport_timeout', cancelledCode: 'dsh_host_read_cancelled' })
      const value = await this.json(response)
      if (signal?.aborted) throw new HubClientError('dsh_host_read_cancelled', false)
      if (controller.signal.aborted) throw new HubClientError('dsh_host_read_transport_timeout', false)
      return value
    } catch (error) {
      if (signal?.aborted) throw new HubClientError('dsh_host_read_cancelled', false)
      if (controller.signal.aborted) throw new HubClientError('dsh_host_read_transport_timeout', false)
      throw error
    } finally { clearTimeout(timer) }
  }

  modelBindingBudgetMs(): number {
    const value = this.options.modelBindingTimeoutMs ?? 30_000
    if (!Number.isSafeInteger(value) || value < 1_000 || value > 30_000) {
      throw new HubClientError('dsh_model_binding_budget_invalid', false)
    }
    return value
  }

  async harnessExecution(runId: string, generation: number, scope: HostScope, signal: AbortSignal) {
    const response = await this.request(`/v1/dsh/sessions/${encodeURIComponent(runId)}/harness-execution?generation=${generation}`, {
      method: 'POST', body: JSON.stringify(scope), headers: { 'content-type': 'application/json' },
    }, 1, [], { signal, timeoutMs: this.modelBindingBudgetMs() })
    return harnessExecutionViewSchema.parse(await this.json(response))
  }

  async recordHarnessRoot(payload: RootConsumption, signal: AbortSignal) {
    const response = await this.request(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/harness-root-consumption`, {
      method: 'PUT', body: JSON.stringify(payload), headers: { 'content-type': 'application/json' },
    }, 1, [], { signal, timeoutMs: this.modelBindingBudgetMs() })
    return witnessSummarySchema.parse(await this.json(response))
  }

  private async providerCallback<T>(path: string, payload: unknown, schema: z.ZodType<T>, signal?: AbortSignal, budgetMs?: number, phase: 'input' | 'emission' | 'finish' = 'input'): Promise<T> {
    const timeoutMs = budgetMs ?? this.modelBindingBudgetMs()
    const capMs = phase === 'finish' ? 60_000 : 30_000
    if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > capMs) {
      throw new HubClientError('dsh_provider_input_budget_elapsed', false)
    }
    let response: Response
    try {
      response = await this.request(path, {
        method: 'PUT', body: JSON.stringify(payload), headers: {
          'content-type': 'application/json', 'x-decision-hub-provider-input-budget-ms': String(timeoutMs),
        },
      }, 1, MODEL_BINDING_ERRORS, { signal, timeoutMs })
    } catch (error) {
      // request() keeps its model-binding ABI; receipt IO has distinct causes.
      if (error instanceof HubClientError && error.code === 'dsh_model_binding_budget_elapsed') {
        throw new HubClientError(`dsh_provider_${phase}_transport_timeout`, false)
      }
      if (error instanceof HubClientError && error.code === 'dsh_model_binding_cancelled') {
        throw new HubClientError(`dsh_provider_${phase}_transport_cancelled`, false)
      }
      if (error instanceof HubClientError && modelBindingErrorCode(error.code)) throw error
      throw new HubClientError('dsh_provider_callback_refused', false)
    }
    signal?.throwIfAborted()
    try { return schema.parse(await this.json(response)) }
    catch {
      throw new HubClientError('dsh_provider_input_receipt_mismatch', false)
    }
  }

  async recordProviderInput(payload: ResearchProviderInputSubmit, signal?: AbortSignal, budgetMs?: number): Promise<ResearchProviderInputRecorded> {
    return this.providerCallback(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/provider-inputs/${encodeURIComponent(payload.dispatch_id)}`,
      payload, researchProviderInputRecordedSchema, signal, budgetMs, 'input')
  }

  async recordProviderToolEmission(payload: ResearchProviderToolEmissionSubmit, signal?: AbortSignal, budgetMs?: number): Promise<ResearchProviderToolEmissionRecorded> {
    return this.providerCallback(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/provider-inputs/${encodeURIComponent(payload.dispatch_id)}/tool-emissions/${encodeURIComponent(payload.call_id)}`,
      payload, researchProviderToolEmissionRecordedSchema, signal, budgetMs, 'emission')
  }

  async recordProviderFinish(payload: ResearchProviderFinishSubmit, signal?: AbortSignal, budgetMs?: number): Promise<ResearchProviderFinishRecorded> {
    return this.providerCallback(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/provider-inputs/${encodeURIComponent(payload.dispatch_id)}/finish`,
      payload, researchProviderFinishRecordedSchema, signal, budgetMs, 'finish')
  }

  async providerToolEmission(runId: string, generation: number, executionSessionId: string, callId: string, signal?: AbortSignal): Promise<ResearchProviderToolEmissionRecorded> {
    const query = new URLSearchParams({ generation: String(generation), execution_session_id: executionSessionId })
    let response: Response
    try {
      response = await this.request(`/v1/dsh/sessions/${encodeURIComponent(runId)}/provider-tool-emissions/${encodeURIComponent(callId)}?${query}`,
        { method: 'GET' }, 1, MODEL_BINDING_ERRORS, { signal, timeoutMs: this.modelBindingBudgetMs() })
    } catch (error) {
      if (error instanceof HubClientError && modelBindingErrorCode(error.code)) throw error
      throw new HubClientError('dsh_provider_emission_unavailable', false)
    }
    signal?.throwIfAborted()
    try { return researchProviderToolEmissionRecordedSchema.parse(await this.json(response)) }
    catch {
      throw new HubClientError('dsh_provider_emission_receipt_mismatch', false)
    }
  }

  /** Separate immutable observation, one transport attempt, never part of result_hash. */
  async recordNativeConversationCensus(payload: NativeConversationCensusV1, signal: AbortSignal, budgetMs: number) {
    if (!Number.isSafeInteger(budgetMs) || budgetMs < 1 || budgetMs > this.modelBindingBudgetMs()) {
      throw new HubClientError('dsh_native_census_budget_invalid', false)
    }
    const { census_sha256, ...body } = payload
    const encoded = nativeCensusCanonical(payload)
    if (Buffer.byteLength(encoded, 'utf8') > 8_388_608
      || createHash('sha256').update(nativeCensusCanonical(body), 'utf8').digest('hex') !== census_sha256) {
      throw new HubClientError('dsh_native_census_original_invalid', false)
    }
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), budgetMs)
    const bounded = AbortSignal.any([signal, controller.signal])
    try {
      bounded.throwIfAborted()
      const request = this.request(
        `/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/native-conversation-censuses/${payload.generation}`,
        { method: 'POST', body: encoded, headers: { 'content-type': 'application/json',
          'x-decision-hub-provider-input-budget-ms': String(budgetMs) } }, 1, [], { signal: bounded, timeoutMs: budgetMs })
      // The transport can synchronously abort its supplied signal. Attach a
      // rejection handler before the lifetime helper checks the new state.
      void request.catch(() => undefined)
      const response = await requestLifetime(request, bounded)
      const result = nativeConversationCensusRecordedSchema.parse(await requestLifetime(this.json(response), bounded))
      bounded.throwIfAborted()
      if (result.run_id !== payload.run_id || result.generation !== payload.generation || result.census_sha256 !== census_sha256
        || result.reference.run_id !== payload.run_id || result.reference.role !== `native_conversation_census:${payload.generation}`
        || result.reference.schema_version !== 'research-native-conversation-census.v1') {
        throw new HubClientError('dsh_native_census_receipt_mismatch', false)
      }
      return result
    } catch (error) {
      if (signal.aborted) throw new HubClientError('dsh_native_census_transport_cancelled', false)
      if (controller.signal.aborted) throw new HubClientError('dsh_native_census_transport_timeout', false)
      if (error instanceof HubClientError && error.code.startsWith('dsh_native_census_')) throw error
      throw new HubClientError('dsh_native_census_recording_refused', false)
    } finally { clearTimeout(timer); controller.abort() }
  }

  async terminalAuthority(runId: string, signal?: AbortSignal): Promise<TerminalAuthority> {
    const response = await this.request(`/v1/dsh/sessions/${encodeURIComponent(runId)}/terminal-quiescence-authority`, { method: 'GET' }, 1, [], { signal })
    return terminalAuthoritySchema.parse(await this.json(response))
  }

  async businessStatus(runId: string, signal?: AbortSignal, deadlineAt?: string): Promise<DshBusinessStatus> {
    if (deadlineAt !== undefined) return dshBusinessStatusSchema.parse(await this.managedRead(
      `/v1/dsh/sessions/${encodeURIComponent(runId)}/business-status`, signal, deadlineAt))
    const response = await this.request(`/v1/dsh/sessions/${encodeURIComponent(runId)}/business-status`, { method: 'GET' })
    return dshBusinessStatusSchema.parse(await this.json(response))
  }

  async researchDetail(runId: string, signal?: AbortSignal, deadlineAt?: string): Promise<ResearchRunDetailView> {
    if (deadlineAt !== undefined) return researchRunDetailViewSchema.parse(await this.managedRead(
      `/v1/research/runs/${encodeURIComponent(runId)}`, signal, deadlineAt))
    const response = await this.request(`/v1/research/runs/${encodeURIComponent(runId)}`, { method: 'GET' }, this.options.attempts, [], { signal })
    return researchRunDetailViewSchema.parse(await this.json(response))
  }

  async researchInbox(limit = 100): Promise<ResearchInboxView> {
    const bounded = Math.max(1, Math.min(500, Math.trunc(limit)))
    const response = await this.request(`/v1/research/inbox?limit=${bounded}`, { method: 'GET' })
    return researchInboxViewSchema.parse(await this.json(response))
  }

  async dataJobs(limit = 20): Promise<unknown> {
    const bounded = Math.max(1, Math.min(100, Math.trunc(limit)))
    const response = await this.request(`/v1/data-jobs?limit=${bounded}`, { method: 'GET' })
    return this.json(response)
  }

  async researchObservability(runId: string): Promise<ResearchObservabilityView> {
    const response = await this.request(
      `/v1/research/runs/${encodeURIComponent(runId)}/observability`,
      { method: 'GET' },
    )
    return researchObservabilityViewSchema.parse(await this.json(response))
  }

  async researchValueEvaluation(runId: string): Promise<ResearchValueEvaluation> {
    const response = await this.request(
      `/v1/research/runs/${encodeURIComponent(runId)}/value-evaluation`,
      { method: 'GET' },
    )
    return researchValueEvaluationSchema.parse(await this.json(response))
  }

  async accepted(payload: DshSessionAccepted): Promise<void> {
    await this.json(await this.request(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/accepted`, {
      method: 'PUT', body: JSON.stringify(payload), headers: { 'content-type': 'application/json' },
    }))
  }

  async bindModel(payload: DshModelDispatchBinding, signal?: AbortSignal, harness?: { witnessHash: string; budgetMs: number }): Promise<void> {
    const timeoutMs = harness?.budgetMs ?? this.options.modelBindingTimeoutMs ?? 30_000
    if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1_000 || timeoutMs > 30_000) {
      throw new HubClientError('dsh_model_binding_budget_invalid', false)
    }
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), timeoutMs)
    const lifetime = signal ? AbortSignal.any([signal, controller.signal]) : controller.signal
    const operation = async () => {
      lifetime.throwIfAborted()
      const response = await this.request(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/model-binding`, {
      method: 'PUT', body: JSON.stringify(payload), headers: { 'content-type': 'application/json', 'x-decision-hub-model-binding-budget-ms': String(timeoutMs),
        ...(harness ? { 'x-decision-hub-harness-witness': harness.witnessHash } : {}), },
      }, 1, MODEL_BINDING_ERRORS, { signal: lifetime, timeoutMs })
      const receipt = dshModelDispatchBindingSchema.parse(await this.json(response))
      lifetime.throwIfAborted()
      if (Object.keys(payload).some(key => receipt[key as keyof DshModelDispatchBinding] !== payload[key as keyof DshModelDispatchBinding])) {
        throw new HubClientError('dsh_model_binding_receipt_mismatch', false)
      }
    }
    try { await requestLifetime(operation(), lifetime) }
    catch (error) {
      if (signal?.aborted) throw new HubClientError('dsh_model_binding_cancelled', false)
      if (controller.signal.aborted) throw new HubClientError('dsh_model_binding_budget_elapsed', false)
      throw error
    } finally { clearTimeout(timer) }
  }

  async status(payload: DshSessionStatus): Promise<void> {
    await this.json(await this.request(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/status`, {
      method: 'PUT', body: JSON.stringify(payload), headers: { 'content-type': 'application/json' },
    }))
  }

  async terminal(payload: DshSessionCompletion): Promise<void> {
    await this.json(await this.request(`/v1/dsh/sessions/${encodeURIComponent(payload.run_id)}/terminal`, {
      method: 'PUT', body: JSON.stringify(payload), headers: { 'content-type': 'application/json' },
    }))
  }

  async researchIntake(payload: DshResearchIntake, idempotencyKey: string): Promise<ResearchRunQueued> {
    const eventHint = researchEventHint(payload.text)
    const response = await this.request('/v1/research/observations', {
      method: 'POST',
      body: JSON.stringify({
        text: payload.text,
        source_id: payload.source_id,
        source_type: 'manual',
        language: payload.language,
        ...(eventHint === null ? {} : { event_hint: eventHint }),
      }),
      headers: {
        'content-type': 'application/json',
        'idempotency-key': idempotencyKey,
      },
    })
    return researchRunQueuedSchema.parse(await this.json(response))
  }

  async researchCommand(runId: string, payload: ResearchRunCommand): Promise<ResearchRunCommandResult> {
    const response = await this.request(`/v1/research/runs/${encodeURIComponent(runId)}/commands`, {
      method: 'POST',
      body: JSON.stringify(payload),
      headers: {
        'content-type': 'application/json',
        'idempotency-key': payload.request_id,
        'x-owner-id': this.options.ownerId,
      },
    })
    return researchRunCommandResultSchema.parse(await this.json(response))
  }

  private async request(path: string, init: RequestInit, attempts = this.options.attempts, knownErrors: readonly string[] = [], control: { signal?: AbortSignal; timeoutMs?: number; timeoutCode?: string; cancelledCode?: string } = {}): Promise<Response> {
    let last: unknown
    for (let attempt = 1; attempt <= attempts; attempt += 1) {
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), control.timeoutMs ?? this.options.timeoutMs)
      const signal = control.signal ? AbortSignal.any([controller.signal, control.signal]) : controller.signal
      try {
        signal.throwIfAborted()
        const response = await this.fetchImpl(new URL(path, this.options.baseUrl), {
          ...init,
          signal,
          headers: {
            'x-decision-hub-bridge-key': this.options.callbackKey,
            ...init.headers,
          },
        })
        if (control.signal?.aborted) throw new HubClientError(control.cancelledCode ?? 'dsh_model_binding_cancelled', false)
        if (control.timeoutMs !== undefined && controller.signal.aborted) throw new HubClientError(control.timeoutCode ?? 'dsh_model_binding_budget_elapsed', false)
        if (response.ok) return response
        if (response.status < 500 || attempt === attempts) {
          if (knownErrors.length > 0 && response.status === 409) {
            let body: unknown
            try { body = await response.json() } catch { /* Generic HTTP error for a non-JSON reply. */ }
            const detail = typeof body === 'object' && body !== null && 'detail' in body ? body.detail : null
            if (typeof detail === 'string' && knownErrors.includes(detail)) {
              throw new HubClientError(detail, detail === 'dsh_model_binding_writer_busy')
            }
          }
          throw new HubClientError(`host_hub_http_${response.status}`, response.status >= 500)
        }
        last = new Error(`Hub returned ${response.status}`)
      } catch (error) {
        if (control.signal?.aborted) throw new HubClientError(control.cancelledCode ?? 'dsh_model_binding_cancelled', false)
        if (control.timeoutMs !== undefined && controller.signal.aborted) throw new HubClientError(control.timeoutCode ?? 'dsh_model_binding_budget_elapsed', false)
        // A pre-BEGIN busy cause is recoverable after service recovery, but this
        // callback never replays it or replaces its typed cause with transport failure.
        if (error instanceof HubClientError && (!error.retryable || error.code === 'dsh_model_binding_writer_busy')) throw error
        last = error
        if (attempt === attempts) break
      } finally {
        clearTimeout(timer)
      }
    }
    throw new HubClientError('host_callback_unreachable', true, safeErrorMessage(last))
  }

  private async json(response: Response): Promise<unknown> {
    try { return await response.json() } catch (error) {
      throw new HubClientError('host_hub_response_invalid', false, error)
    }
  }
}
