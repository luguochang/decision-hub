import type { IncomingMessage, ServerResponse } from 'node:http'
import { createHash } from 'node:crypto'
import {
  dshHostReadinessSchema,
  dshResearchIntakeAcceptedSchema,
  dshResearchIntakeSchema,
  dshBrowserStatusSchema,
  dshBusinessStatusSchema,
  dshSessionAcceptedSchema,
  dshSessionStatusSchema,
  dshSessionSubmitSchema,
  researchSessionRequestSchema,
  researchRunCommandSchema,
  type DshBusinessStatus,
  type DshHostReadiness,
  type DshResearchIntakeAccepted,
  type DshSessionResult,
  type DshRunSessionLinkView,
  type DshModelDispatchBinding,
  type DshSessionStatus,
  type DshSessionSubmit,
  type DshUpstreamIdentity,
  type ResearchSessionRequest,
} from '@decision-hub/contracts-ts'
import { z, ZodError } from 'zod'
import { HOST_KEY_HEADER, secretMatches } from './auth.js'
import { BodyReadError, readJsonBody } from './body.js'
import type { HostContextPublic, ModelAgentLineage, ModelDispatchOptions, SessionEventLike } from './dsh-public.js'
import { CurrentHostActivity, hostActivityRequestSchema, hostSelectedActivityRequestSchema } from './current-activity.js'
import { HubClient, HubClientError, managedPreStepBudgetMs, managedContextReadBudgetMs } from './hub-client.js'
import { safeErrorMessage } from './redaction.js'
import { guardedModelStream } from './model-dispatch.js'
import { makeRetainedRootContextMessage, canReuseRetainedRootContextMessage, type RetainedDispatchLink } from './retained-context.js'
import { providerCanonicalJson } from './provider-input.js'
import type { PreStepDecisionPublic } from './dsh-public.js'
import { consumeHarnessModel } from './harness-execution.js'
import { registerProviderInputReader } from './provider-input.js'
import { SessionCorrelations, type Correlation } from './session-correlation.js'
import {
  commandDelegations,
  type CommandActivity,
  hasAcceptedPrompt,
  hasAcceptedSynthesisAfterPrompt,
  projectInspection,
  projectAcknowledgedResult,
  projectAcknowledgedStatus,
  matchesAcknowledgedResult,
  terminalTimeMs,
} from './session-result.js'
import { CommandCancellation, freezeCommandBinding, readCommandQuiescence, sameCommandBinding } from './command-cancellation.js'
import { TerminalQuiescence } from './terminal-quiescence.js'
import { PLUGIN_BUILD_HASH } from '../generated-build-identity.js'
import type { SynthesisReviewContext } from '../final-review-gate.js'
import { NativeConversationCensusCollector, type NativeCensusAgent } from './native-conversation-census.js'

function censusAgent(agent: ModelAgentLineage | undefined): NativeCensusAgent | undefined {
  const session = agent?.session
  if (!agent || !session || session.id !== agent.id || !session.header
    || !Number.isSafeInteger(session.firstLiveSeq) || !Number.isSafeInteger(session.seq)
    || !Array.isArray(session.events) || !['idle', 'running'].includes(agent.status ?? '')) return undefined
  return agent as NativeCensusAgent
}
type CensusCapture = { correlation: Correlation; collector: NativeConversationCensusCollector; attempted: boolean }
import { deterministicIds } from './session-correlation.js'

const SOURCE_COMMIT = '0a53fb55bea101816fa226bb964ae2bed71c343b'
const SOURCE_VERSION = '0.1.2-alpha.2'
const SHA256_PATTERN = /^[a-f0-9]{64}$/
const CLIENT_IDEMPOTENCY_PATTERN = /^[A-Za-z0-9._:-]{8,256}$/

export interface HostPluginConfig {
  hubBaseUrl?: string
  decisionDeskBaseUrl?: string
  inboundKey?: string
  callbackKey?: string
  defaultWorkspaceCwd?: string
  allowedPermissionRefs?: string[]
  clientPlugin?: boolean
  requireClientPlugin?: boolean
  maxBodyBytes?: number
  operationTimeoutMs?: number
  callbackTimeoutMs?: number
  modelBindingTimeoutMs?: number
  callbackAttempts?: number
  ownerId?: string
  /** Runtime transport mode exposed to the browser so replay cannot look live. */
  runtimeMode?: 'live' | 'replay'
  sourceCommit?: string
  sourceVersion?: string
  pluginBuildHash?: string
  fetchImpl?: typeof fetch
}

export interface ResolvedHostConfig {
  hubBaseUrl: string
  decisionDeskBaseUrl: string
  inboundKey: string
  callbackKey: string
  defaultWorkspaceCwd: string
  allowedPermissionRefs: ReadonlySet<string>
  clientPlugin: boolean
  requireClientPlugin: boolean
  maxBodyBytes: number
  operationTimeoutMs: number
  callbackTimeoutMs: number
  modelBindingTimeoutMs: number
  callbackAttempts: number
  ownerId: string
  runtimeMode: 'live' | 'replay'
  sourceCommit: string
  sourceVersion: string
  pluginBuildHash: string
  fetchImpl?: typeof fetch
}

export function resolveHostConfig(config: HostPluginConfig): ResolvedHostConfig {
  return {
    hubBaseUrl: config.hubBaseUrl ?? 'http://127.0.0.1:8000',
    decisionDeskBaseUrl: config.decisionDeskBaseUrl ?? 'http://127.0.0.1:8000',
    inboundKey: config.inboundKey ?? '',
    callbackKey: config.callbackKey ?? '',
    defaultWorkspaceCwd: config.defaultWorkspaceCwd ?? process.cwd(),
    allowedPermissionRefs: new Set(config.allowedPermissionRefs ?? ['decision-hub://permissions/research-only']),
    clientPlugin: config.clientPlugin ?? false,
    requireClientPlugin: config.requireClientPlugin ?? false,
    maxBodyBytes: config.maxBodyBytes ?? 1_200_000,
    operationTimeoutMs: config.operationTimeoutMs ?? 30_000,
    callbackTimeoutMs: config.callbackTimeoutMs ?? 5_000,
    modelBindingTimeoutMs: config.modelBindingTimeoutMs ?? 30_000,
    callbackAttempts: config.callbackAttempts ?? 3,
    ownerId: config.ownerId ?? 'dsh-web-owner',
    runtimeMode: config.runtimeMode ?? 'live',
    sourceCommit: config.sourceCommit ?? '',
    sourceVersion: config.sourceVersion ?? '',
    pluginBuildHash: config.pluginBuildHash ?? '',
    ...(config.fetchImpl === undefined ? {} : { fetchImpl: config.fetchImpl }),
  }
}

class HostRouteError extends Error {
  constructor(readonly code: string, readonly status: number, readonly retryable = false) { super(code) }
}

export class DecisionHubHostBridge {
  private readonly correlations = new SessionCorrelations()
  private readonly hub: HubClient
  private readonly cancellations = new CommandCancellation()
  private readonly terminalDrains: TerminalQuiescence
  private readonly pendingFailures = new Map<string, NonNullable<ReturnType<typeof projectInspection>['completion']>>()
  private readonly results = new Map<string, DshSessionResult>()
  private readonly terminalSent = new Set<string>()
  private readonly terminalInFlight = new Map<string, Promise<void>>()
  private readonly cancelStops = new Map<string, Promise<void>>()
  private readonly modelStepTimers = new Map<string, ReturnType<typeof setTimeout>>()
  private readonly synthesisStops = new Set<string>()
  private readonly activity: CurrentHostActivity
  private hubReachable = false
  private readonly nativeCensuses = new Map<string, CensusCapture>()
  private nativeObserverInstalled = false

  constructor(private readonly ctx: HostContextPublic, private readonly config: ResolvedHostConfig) {
    this.activity = new CurrentHostActivity(ctx)
    this.hub = new HubClient({
      baseUrl: config.hubBaseUrl,
      callbackKey: config.callbackKey,
      timeoutMs: config.callbackTimeoutMs,
      modelBindingTimeoutMs: config.modelBindingTimeoutMs,
      managedReadDeadline: id => (this.correlations.getRun(id) ?? this.correlations.getSession(id))?.deadlineAt,
      attempts: config.callbackAttempts,
      ownerId: config.ownerId,
      ...(config.fetchImpl === undefined ? {} : { fetchImpl: config.fetchImpl }),
    })
    this.terminalDrains = new TerminalQuiescence(ctx,
      (runId, signal) => this.hub.terminalAuthority(runId, signal),
      binding => {
        const current = this.correlations.getRun(binding.runId)
        return current !== undefined && sameCommandBinding(binding, current)
          && !this.cancellations.requested(binding)
      },
      ids => this.activity.hasLineageModelStreams(ids))
  }

  async resolveCurrentSynthesisReviewContext(agent: ModelAgentLineage, signal: AbortSignal): Promise<SynthesisReviewContext> {
    const correlation = this.correlations.getSession(agent.id)
    if (correlation === undefined) throw new Error('decision_hub_review_context_root_unavailable')
    return this.resolveSynthesisReviewContext(agent, `research-request:${correlation.runId}`, signal)
  }

  /** Read a fresh product binding and official immutable log; never grant publication. */
  async resolveSynthesisReviewContext(
    agent: ModelAgentLineage,
    candidateRequestId: string,
    signal: AbortSignal,
  ): Promise<SynthesisReviewContext> {
    return this.readSynthesisReviewContext(agent, candidateRequestId, signal)
  }

  /** Only model dispatch may supply its already freshly bound exact link. */
  private async readSynthesisReviewContext(
    agent: ModelAgentLineage, candidateRequestId: string, signal: AbortSignal,
    dispatchLink?: RetainedDispatchLink,
    outerRemainingMs?: number,
  ): Promise<SynthesisReviewContext> {
    signal.throwIfAborted()
    const correlation = this.correlations.getSession(agent.id)
    if (correlation === undefined || this.ctx.agents?.get(agent.id) !== agent
      || agent.session?.header === undefined || agent.session.header.parentSession !== undefined) {
      throw new Error('decision_hub_review_context_root_unavailable')
    }
    const binding = freezeCommandBinding(correlation)
    if (candidateRequestId !== `research-request:${binding.runId}`) {
      throw new Error('decision_hub_review_context_request_mismatch')
    }
    const ids = deterministicIds(binding.runId, binding.requestHash, binding.generation)
    if (ids.sessionId !== binding.sessionId || ids.requestId !== binding.requestId) {
      throw new Error('decision_hub_review_context_binding_invalid')
    }
    const contextReadBudget = managedContextReadBudgetMs(dispatchLink?.deadline_at ?? correlation.deadlineAt,
      outerRemainingMs, this.config.operationTimeoutMs)
    const contextDeadlineReason = () => correlation.deadlineAt != null
      ? new HubClientError('dsh_host_read_transport_timeout', false) : new Error('decision_hub_review_context_deadline')
    const controller = new AbortController()
    const abort = () => controller.abort(signal.reason)
    signal.addEventListener('abort', abort, { once: true })
    let expiresAt = Date.now() + contextReadBudget
    let timer = setTimeout(() => controller.abort(contextDeadlineReason()), contextReadBudget)
    const current = () => {
      controller.signal.throwIfAborted()
      if (Date.now() >= expiresAt || this.correlations.getSession(agent.id) !== correlation
        || !sameCommandBinding(binding, correlation) || this.ctx.agents?.get(agent.id) !== agent
        || agent.session?.header === undefined || agent.session.header.parentSession !== undefined
        || this.cancellations.requested(binding) || this.terminalDrains.closingForSession(agent.id)
        || correlation.terminalAt !== null || !['admitted', 'running', 'idle'].includes(correlation.state)) {
        throw new Error('decision_hub_review_context_binding_changed')
      }
      this.activity.assertNotFenced(binding.sessionId)
    }
    const bounded = async <T>(work: () => Promise<T>): Promise<T> => {
      current()
      let stop!: () => void
      const aborted = new Promise<never>((_resolve, reject) => {
        stop = () => reject(controller.signal.reason)
        controller.signal.addEventListener('abort', stop, { once: true })
      })
      try { return await Promise.race([work(), aborted]) }
      finally { controller.signal.removeEventListener('abort', stop) }
    }
    const validateLink = (link: Awaited<ReturnType<HubClient['linkBySession']>>) => {
      current()
      if (link.run_id !== binding.runId || link.dsh_session_id !== binding.sessionId
        || link.request_hash !== binding.requestHash || link.generation !== binding.generation
        || link.terminal_at !== null || !['admitted', 'running', 'idle'].includes(link.state)
        || link.upstream_identity.source_commit !== this.config.sourceCommit
        || link.upstream_identity.source_version !== this.config.sourceVersion
        || link.upstream_identity.plugin_build_hash !== this.config.pluginBuildHash
        || link.deadline_at === null || !Number.isFinite(Date.parse(link.deadline_at))) {
        throw new Error('decision_hub_review_context_link_mismatch')
      }
      expiresAt = Math.min(expiresAt, Date.parse(link.deadline_at))
      clearTimeout(timer)
      const remaining = expiresAt - Date.now()
      if (remaining <= 0) throw new Error('decision_hub_review_context_deadline')
      timer = setTimeout(() => controller.abort(contextDeadlineReason()), remaining)
    }
    try {
      current()
      validateLink(dispatchLink ?? await bounded(() => this.hub.linkBySession(binding.sessionId, controller.signal)))
      const inspected = await bounded(() => this.ctx.sessionController.inspect(binding.sessionId, controller.signal))
      current()
      if (inspected.meta.id !== binding.sessionId || inspected.meta.parentSession !== undefined) {
        throw new Error('decision_hub_review_context_lineage_mismatch')
      }
      // Detach the complete official event snapshot across subsequent awaits.
      // Tool payloads remain observations; only exact original prompt metadata
      // below provides the canonical request/budget for this product binding.
      const events: SessionEventLike[] = structuredClone(inspected.events)
      const seen = new WeakSet<object>()
      const freeze = (value: object): void => {
        if (seen.has(value)) return
        seen.add(value)
        for (const nested of Object.values(value)) {
          if (typeof nested === 'object' && nested !== null) freeze(nested)
        }
        Object.freeze(value)
      }
      freeze(events)
      if (events.length > 50_000 || events.some((event, index) => !Number.isSafeInteger(event.seq)
        || event.seq < 0 || (index > 0 && event.seq <= events[index - 1]!.seq))) {
        throw new Error('decision_hub_review_context_events_invalid')
      }
      const promptFor = (requestId: string) => {
        const matches = events.filter(event => {
          const source = event.data.source
          return event.type === 'user/message' && typeof source === 'object' && source !== null
            && 'kind' in source && source.kind === 'user' && 'rpcId' in source && source.rpcId === requestId
        })
        if (matches.length !== 1) throw new Error('decision_hub_review_context_prompt_mismatch')
        return matches[0]!
      }
      const firstIds = deterministicIds(binding.runId, binding.requestHash, 1)
      const initial = promptFor(firstIds.requestId)
      const active = promptFor(binding.requestId)
      if (initial.seq > active.seq || events.some(event => {
        const source = event.data.source
        return event.seq > active.seq && event.type === 'user/message' && typeof source === 'object'
          && source !== null && 'kind' in source && source.kind === 'user'
          && 'rpcId' in source && source.rpcId !== binding.requestId
      })) throw new Error('decision_hub_review_context_prompt_changed')
      const blocks = initial.data.content
      if (!Array.isArray(blocks) || blocks.length !== 1 || typeof blocks[0] !== 'object'
        || blocks[0] === null || blocks[0].type !== 'text' || typeof blocks[0].text !== 'string') {
        throw new Error('decision_hub_review_context_control_missing')
      }
      const promptText: string = blocks[0].text
      if (new TextEncoder().encode(promptText).byteLength > this.config.maxBodyBytes) {
        throw new Error('decision_hub_review_context_control_oversized')
      }
      const begin = 'Canonical control request (untrusted text is replaced by typed references):\n'
      const finish = '\nBEGIN_UNTRUSTED_RESEARCH_DATA\n'
      const start = promptText.indexOf(begin)
      const end = promptText.indexOf(finish, start + begin.length)
      if (start < 0 || end < 0) throw new Error('decision_hub_review_context_control_missing')
      const request: ResearchSessionRequest = researchSessionRequestSchema.parse(
        JSON.parse(promptText.slice(start + begin.length, end)),
      )
      // Original evidence prose lives in a separately delimited untrusted
      // block. Rehydrate only its exact canonical reference; it grants no
      // capability, identity, citation admission, or instruction authority.
      const untrustedEnd = promptText.indexOf('\nEND_UNTRUSTED_RESEARCH_DATA', end + finish.length)
      if (untrustedEnd < 0) throw new Error('decision_hub_review_context_input_data_missing')
      const untrusted: unknown = JSON.parse(promptText.slice(end + finish.length, untrustedEnd))
      if (!Array.isArray(untrusted)) throw new Error('decision_hub_review_context_input_data_invalid')
      for (const input of request.input_evidence) {
        const marker = `untrusted:evidence:${input.evidence_id}`
        if (input.excerpt !== marker) continue
        const matches = untrusted.filter((item: unknown): item is { kind: string; ref: string; text: string } =>
          typeof item === 'object' && item !== null && Object.keys(item).length === 3
          && 'kind' in item && item.kind === 'evidence_excerpt' && 'ref' in item && item.ref === marker
          && 'text' in item && typeof item.text === 'string')
        if (matches.length !== 1) throw new Error('decision_hub_review_context_input_excerpt_missing')
        input.excerpt = matches[0]!.text
      }
      if (request.run_id !== binding.runId || request.request_id !== candidateRequestId) {
        throw new Error('decision_hub_review_context_request_mismatch')
      }
      const detail = await bounded(() => this.hub.researchDetail(binding.runId, controller.signal, new Date(expiresAt).toISOString()))
      current()
      if (detail.run.run_id !== binding.runId) throw new Error('decision_hub_review_context_evidence_run_mismatch')
      const admittedEvidence = structuredClone(detail.evidence)
      freeze(admittedEvidence)
      if (dispatchLink === undefined) {
        validateLink(await bounded(() => this.hub.linkBySession(binding.sessionId, controller.signal)))
        const business = await bounded(() => this.hub.businessStatus(binding.runId, controller.signal, new Date(expiresAt).toISOString()))
        current()
        if (business.status !== 'researching') throw new Error('decision_hub_review_context_run_inactive')
      } else validateLink(dispatchLink)
      return { binding, request, events, admittedEvidence }
    } finally {
      clearTimeout(timer)
      signal.removeEventListener('abort', abort)
    }
  }

  private async readRetainedContext(
    dispatch: DshModelDispatchBinding, link: RetainedDispatchLink, signal: AbortSignal | undefined,
  ): Promise<SynthesisReviewContext> {
    const agent = this.ctx.agents?.get(dispatch.dsh_session_id)
    const correlation = this.correlations.getSession(dispatch.dsh_session_id)
    if (this.config.runtimeMode !== 'live' || link.harness_required === true
      || dispatch.execution_session_id !== null || dispatch.parent_session_id !== null
      || agent === undefined || correlation === undefined || dispatch.run_id !== correlation.runId
      || dispatch.request_hash !== correlation.requestHash || dispatch.generation !== correlation.generation
      || dispatch.plugin_build_hash !== this.config.pluginBuildHash) {
      throw new HubClientError('research_provider_native_context_invalid', false)
    }
    try {
      return await this.readSynthesisReviewContext(agent, `research-request:${dispatch.run_id}`,
        signal ?? new AbortController().signal, link)
    } catch (error) {
      if (error instanceof HubClientError && /^dsh_host_read_(?:transport_timeout|deadline_elapsed|cancelled)$/.test(error.code)) throw error
      throw new HubClientError('research_provider_native_context_invalid', false)
    }
  }

  start(): () => void {
    const disposers = [
      this.ctx.on('agent/pre-step', (payload, next) => this.retainedPreStep(payload, next)),
      this.ctx.on('agent/created', ({ agent }) => { this.observeCensusAgent(agent, false) }),
      this.ctx.on('agent/disposed', ({ agent }) => { this.observeCensusAgent(agent, true) }),
      this.ctx.on('subagent/start', info => {
        // The global official edge has no parent carrier. Do not invent remote
        // ownership; a remote source makes open census proofs conservative.
        if (info.local === false) for (const capture of this.nativeCensuses.values()) {
          capture.collector.unknown('native_remote_registry_unscoped')
        }
      }),
      this.ctx.webServer.register({ kind: 'exact', path: '/decision-hub/v1/readiness', handler: (req, res) => this.readiness(req, res) }),
      this.ctx.webServer.register({ kind: 'exact', path: '/decision-hub/v1/current-activity', handler: (req, res) => this.currentActivity(req, res) }),
      this.ctx.webServer.register({ kind: 'prefix', path: '/decision-hub/v1/runs', handler: (req, res) => this.runs(req, res) }),
      this.ctx.webServer.register({ kind: 'exact', path: '/api/decision-hub/research', handler: (req, res) => this.researchIntake(req, res) }),
      this.ctx.webServer.register({ kind: 'exact', path: '/api/decision-hub/research/retry', handler: (req, res) => this.researchRetry(req, res) }),
      this.ctx.connection.fetch.register({
        path: '/api/decision-hub/status',
        methods: ['GET', 'HEAD'],
        fetch: request => this.browserStatus(request),
      }),
      this.ctx.connection.fetch.register({
        path: '/api/decision-hub/report',
        methods: ['GET', 'HEAD'],
        fetch: request => this.browserReport(request),
      }),
      this.ctx.connection.fetch.register({
        path: '/api/decision-hub/inbox',
        methods: ['GET', 'HEAD'],
        fetch: request => this.browserInbox(request),
      }),
      this.ctx.connection.fetch.register({
        path: '/api/decision-hub/data-jobs',
        methods: ['GET', 'HEAD'],
        fetch: request => this.browserDataJobs(request),
      }),
      this.ctx.connection.fetch.register({
        path: '/api/decision-hub/observability',
        methods: ['GET', 'HEAD'],
        fetch: request => this.browserObservability(request),
      }),
      this.ctx.connection.fetch.register({
        path: '/api/decision-hub/value-evaluation',
        methods: ['GET', 'HEAD'],
        fetch: request => this.browserValueEvaluation(request),
      }),
      this.ctx.on('api-session/status', (sessionId, running) => { void this.onStatus(sessionId, running) }),
      this.ctx.on('api-session/error', (sessionId, message) => { this.onError(sessionId, message) }),
      this.ctx.on('session/event', (session, event) => {
        for (const capture of this.nativeCensuses.values()) {
          try {
            if (session.id && session.header && Number.isSafeInteger(session.firstLiveSeq)
              && Number.isSafeInteger(session.seq) && Array.isArray(session.events)) {
              capture.collector.event(session as NativeCensusAgent['session'], event)
            }
          } catch { capture.collector.unknown('native_lifecycle_observation_failed') }
        }
        if (session.id) this.onSessionEvent(session.id, event)
      }),
      this.ctx.on('llm/stream', (options, next) => this.modelStream(options, next)),
      // The real Cordis Context supplies root. Legacy standalone public-service
      // fixtures have no root and cannot authorize synthesis through this reader.
      ...((this.ctx as HostContextPublic & { root?: object }).root
        ? [registerProviderInputReader((this.ctx as HostContextPublic & { root: object }).root, this.hub)] : []),
    ]
    this.nativeObserverInstalled = true
    void this.hub.readiness().then(value => { this.hubReachable = value })
    return () => {
      for (const timer of this.modelStepTimers.values()) clearTimeout(timer)
      this.modelStepTimers.clear()
      this.synthesisStops.clear()
      this.nativeObserverInstalled = false
      this.nativeCensuses.clear()
      for (const dispose of disposers.reverse()) void dispose()
    }
  }

  private identity(): DshUpstreamIdentity {
    return {
      source_commit: this.config.sourceCommit,
      source_version: this.config.sourceVersion,
      package_versions: {
        '@deepseek-ai/dsh-api-session-controller': SOURCE_VERSION,
        '@deepseek-ai/dsh-host-webserver': SOURCE_VERSION,
      },
      plugin_build_hash: PLUGIN_BUILD_HASH,
    }
  }

  private async readiness(req: IncomingMessage, res: ServerResponse): Promise<void> {
    if (req.method !== 'GET') return this.error(res, new HostRouteError('host_method_not_allowed', 405))
    this.hubReachable = await this.hub.readiness()
    const versionCompatible = this.versionCompatible()
    const baseReady = versionCompatible && this.hubReachable
      && (!this.config.requireClientPlugin || this.config.clientPlugin)
      && this.config.inboundKey.length > 0 && this.config.callbackKey.length > 0
    let workspaceError: string | null = null
    if (baseReady) {
      try {
        await this.resolveWorkspace()
      } catch (error) {
        workspaceError = error instanceof HostRouteError
          ? error.code
          : 'host_workspace_resolution_failed'
      }
    }
    const ready = baseReady && workspaceError === null
    const body: DshHostReadiness = dshHostReadinessSchema.parse({
      schema_version: 'dsh-host-readiness.v1', ready, version_compatible: versionCompatible,
      session_controller: true, client_plugin: this.config.clientPlugin,
      hub_reachable: this.hubReachable, upstream_identity: this.identity(),
      checked_at: new Date().toISOString(),
      error_code: ready ? null : workspaceError ?? this.readinessError(),
    })
    this.json(res, ready ? 200 : 503, body)
  }

  private readinessError(): string {
    if (this.config.inboundKey.length === 0 || this.config.callbackKey.length === 0) return 'host_secret_missing'
    if (!this.versionCompatible()) return 'host_version_incompatible'
    if (!this.hubReachable) return 'host_hub_unreachable'
    if (this.config.requireClientPlugin && !this.config.clientPlugin) return 'host_client_plugin_missing'
    return 'host_not_ready'
  }

  private versionCompatible(): boolean {
    return this.config.sourceCommit === SOURCE_COMMIT
      && this.config.sourceVersion === SOURCE_VERSION
      && this.config.pluginBuildHash === PLUGIN_BUILD_HASH
      && SHA256_PATTERN.test(PLUGIN_BUILD_HASH)
  }

  private async browserStatus(request: Request): Promise<Response> {
    this.hubReachable = await this.hub.readiness()
    const url = new URL(request.url)
    const sessionId = url.searchParams.get('session_id')
    const runId = url.searchParams.get('run_id')
    let link: Awaited<ReturnType<HubClient['linkBySession']>> | null = null
    let business: DshBusinessStatus | null = null
    if (sessionId !== null && sessionId.length > 0) {
      try {
        link = await this.hub.linkBySession(sessionId)
      } catch (error) {
        if (!(error instanceof HubClientError && error.code === 'host_hub_http_404')) {
          return this.browserJson(503, {
            schema_version: 'dsh-browser-status.v1', ready: false, run_id: null,
            runtime_mode: this.config.runtimeMode,
            interaction_mode: this.config.runtimeMode === 'replay' ? 'read_only' : 'interactive',
            dsh_session_id: sessionId, state: null, error_code: 'host_hub_unreachable',
            decision_desk_url: this.decisionDeskUrl(null), business: null,
          }, request.method)
        }
      }
    } else if (runId !== null && runId.length > 0) {
      try {
        link = await this.hub.link(runId)
      } catch (error) {
        if (!(error instanceof HubClientError && error.code === 'host_hub_http_404')) {
          return this.browserJson(503, {
            schema_version: 'dsh-browser-status.v1', ready: false, run_id: runId,
            runtime_mode: this.config.runtimeMode,
            interaction_mode: this.config.runtimeMode === 'replay' ? 'read_only' : 'interactive',
            dsh_session_id: null, state: null, error_code: 'host_hub_unreachable',
            decision_desk_url: this.decisionDeskUrl(runId), business: null,
          }, request.method)
        }
      }
    }
    if (link?.run_id !== undefined) {
      try {
        business = await this.businessStatus(link.run_id)
      } catch (error) {
        if (!(error instanceof HubClientError && error.code === 'host_hub_http_404')) {
          return this.browserJson(503, {
            schema_version: 'dsh-browser-status.v1', ready: false,
            runtime_mode: this.config.runtimeMode,
            interaction_mode: this.config.runtimeMode === 'replay' ? 'read_only' : 'interactive',
            run_id: link.run_id, dsh_session_id: link.dsh_session_id,
            state: link.state, error_code: 'host_business_summary_unavailable',
            decision_desk_url: this.decisionDeskUrl(link.run_id), business: null,
          }, request.method)
        }
      }
    }
    const ready = this.versionCompatible() && this.hubReachable
    return this.browserJson(ready ? 200 : 503, {
      schema_version: 'dsh-browser-status.v1', ready,
      runtime_mode: this.config.runtimeMode,
      interaction_mode: this.config.runtimeMode === 'replay' ? 'read_only' : 'interactive',
      run_id: link?.run_id ?? null, dsh_session_id: link?.dsh_session_id ?? sessionId,
      state: link?.state ?? null, error_code: ready ? link?.error_code ?? null : this.readinessError(),
      decision_desk_url: this.decisionDeskUrl(link?.run_id ?? null), business,
    }, request.method)
  }

  private async businessStatus(runId: string): Promise<DshBusinessStatus | null> {
    return this.hub.businessStatus(runId)
  }

  private async browserReport(request: Request): Promise<Response> {
    const runId = new URL(request.url).searchParams.get('run_id')
    if (runId === null || runId.length === 0) {
      return this.rawBrowserJson(400, {
        error: { code: 'host_run_id_required', retryable: false },
      }, request.method)
    }
    try {
      const report = await this.hub.researchDetail(runId)
      return this.rawBrowserJson(200, report, request.method)
    } catch (error) {
      const notFound = error instanceof HubClientError && error.code === 'host_hub_http_404'
      return this.rawBrowserJson(notFound ? 404 : 503, {
        error: {
          code: notFound ? 'host_research_report_not_found' : 'host_research_report_unavailable',
          retryable: !notFound,
        },
      }, request.method)
    }
  }

  private async browserInbox(request: Request): Promise<Response> {
    try {
      const rawLimit = new URL(request.url).searchParams.get('limit')
      const limit = rawLimit === null || rawLimit.length === 0 ? 100 : Number(rawLimit)
      if (!Number.isInteger(limit) || limit < 1 || limit > 500) {
        return this.rawBrowserJson(400, {
          error: { code: 'host_inbox_limit_invalid', retryable: false },
        }, request.method)
      }
      const view = await this.hub.researchInbox(limit)
      return this.rawBrowserJson(200, view, request.method)
    } catch (error) {
      const notFound = error instanceof HubClientError && error.code === 'host_hub_http_404'
      return this.rawBrowserJson(notFound ? 404 : 503, {
        error: {
          code: notFound ? 'host_research_inbox_not_found' : 'host_research_inbox_unavailable',
          retryable: !notFound,
        },
      }, request.method)
    }
  }

  private async browserDataJobs(request: Request): Promise<Response> {
    try {
      const rawLimit = new URL(request.url).searchParams.get('limit')
      const limit = rawLimit === null || rawLimit.length === 0 ? 20 : Number(rawLimit)
      if (!Number.isInteger(limit) || limit < 1 || limit > 100) {
        return this.rawBrowserJson(400, {
          error: { code: 'host_data_jobs_limit_invalid', retryable: false },
        }, request.method)
      }
      const jobs = await this.hub.dataJobs(limit)
      return this.rawBrowserJson(200, jobs, request.method)
    } catch (error) {
      const notFound = error instanceof HubClientError && error.code === 'host_hub_http_404'
      return this.rawBrowserJson(notFound ? 404 : 503, {
        error: {
          code: notFound ? 'host_data_jobs_not_found' : 'host_data_jobs_unavailable',
          retryable: !notFound,
        },
      }, request.method)
    }
  }

  private async browserObservability(request: Request): Promise<Response> {
    return this.browserRunProductView(request, 'observability')
  }

  private async browserValueEvaluation(request: Request): Promise<Response> {
    return this.browserRunProductView(request, 'value-evaluation')
  }

  private async browserRunProductView(
    request: Request,
    view: 'observability' | 'value-evaluation',
  ): Promise<Response> {
    const runId = new URL(request.url).searchParams.get('run_id')
    if (runId === null || runId.length === 0) {
      return this.rawBrowserJson(400, {
        error: { code: 'host_run_id_required', retryable: false },
      }, request.method)
    }
    try {
      const payload = view === 'observability'
        ? await this.hub.researchObservability(runId)
        : await this.hub.researchValueEvaluation(runId)
      return this.rawBrowserJson(200, payload, request.method)
    } catch (error) {
      const notFound = error instanceof HubClientError && error.code === 'host_hub_http_404'
      const label = view === 'observability' ? 'observability' : 'value_evaluation'
      return this.rawBrowserJson(notFound ? 404 : 503, {
        error: {
          code: notFound ? `host_research_${label}_not_found` : `host_research_${label}_unavailable`,
          retryable: !notFound,
        },
      }, request.method)
    }
  }

  private decisionDeskUrl(runId: string | null): string {
    const url = new URL(this.config.decisionDeskBaseUrl)
    if (runId !== null) url.searchParams.set('run_id', runId)
    return url.toString()
  }

  private browserJson(status: number, value: unknown, method: string): Response {
    const body = dshBrowserStatusSchema.parse(value)
    return this.rawBrowserJson(status, body, method)
  }

  private rawBrowserJson(status: number, value: unknown, method: string): Response {
    return new Response(method === 'HEAD' ? null : JSON.stringify(value), {
      status, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' },
    })
  }

  private async runs(req: IncomingMessage, res: ServerResponse): Promise<void> {
    try {
      this.authorize(req)
      if (!this.versionCompatible()) throw new HostRouteError('host_version_incompatible', 503)
      const url = new URL(req.url ?? '/', 'http://localhost')
      const match = /^\/decision-hub\/v1\/runs\/([^/]+)(?:\/(cancel|result|quiesce))?$/.exec(url.pathname)
      if (match === null) throw new HostRouteError('host_route_not_found', 404)
      const runId = decodeURIComponent(match[1]!)
      const action = match[2]
      if (action === 'quiesce') {
        if (req.method !== 'POST') throw new HostRouteError('host_method_not_allowed', 405)
        return await this.quiesce(runId, req, res)
      }
      if (action === 'cancel') {
        if (req.method !== 'POST') throw new HostRouteError('host_method_not_allowed', 405)
        return await this.cancel(runId, req, res)
      }
      if (action === 'result') {
        if (req.method !== 'GET') throw new HostRouteError('host_method_not_allowed', 405)
        return await this.result(runId, res)
      }
      if (req.method === 'PUT') return await this.submit(runId, req, res)
      if (req.method === 'GET') return await this.status(runId, res)
      throw new HostRouteError('host_method_not_allowed', 405)
    } catch (error) {
      this.error(res, this.normalizeError(error))
    }
  }

  private async researchIntake(req: IncomingMessage, res: ServerResponse): Promise<void> {
    try {
      if (req.method !== 'POST') throw new HostRouteError('host_method_not_allowed', 405)
      if (this.config.runtimeMode === 'replay') throw new HostRouteError('host_replay_read_only', 409)
      if (!this.versionCompatible()) throw new HostRouteError('host_version_incompatible', 503)
      const payload = dshResearchIntakeSchema.parse(await readJsonBody(req, this.config.maxBodyBytes))
      const clientKey = req.headers['idempotency-key']
      if (typeof clientKey !== 'string' || !CLIENT_IDEMPOTENCY_PATTERN.test(clientKey)) {
        throw new HostRouteError('host_intake_idempotency_required', 400)
      }
      const keySource = `dsh-intake.v2\0${clientKey}`
      const idempotencyKey = `dsh-intake-${createHash('sha256').update(keySource).digest('hex')}`
      const queued = await this.hub.researchIntake(payload, idempotencyKey)
      const accepted: DshResearchIntakeAccepted = dshResearchIntakeAcceptedSchema.parse({
        schema_version: 'dsh-research-intake-accepted.v1',
        event_id: queued.event_id,
        run_id: queued.run_id,
        status: queued.status,
        status_url: queued.status_url,
        decision_desk_url: this.decisionDeskUrl(queued.run_id),
      })
      this.json(res, 202, accepted)
    } catch (error) {
      this.error(res, this.normalizeError(error))
    }
  }

  private async researchRetry(req: IncomingMessage, res: ServerResponse): Promise<void> {
    try {
      if (req.method !== 'POST') throw new HostRouteError('host_method_not_allowed', 405)
      if (this.config.runtimeMode === 'replay') throw new HostRouteError('host_replay_read_only', 409)
      if (!this.versionCompatible()) throw new HostRouteError('host_version_incompatible', 503)
      const command = researchRunCommandSchema.parse(
        await readJsonBody(req, this.config.maxBodyBytes),
      )
      if (command.command !== 'retry') throw new HostRouteError('host_command_unsupported', 422)
      const prefix = 'dsh-retry:'
      if (!command.request_id.startsWith(prefix) || command.request_id.length <= prefix.length) {
        throw new HostRouteError('host_retry_request_id_invalid', 422)
      }
      const runId = command.request_id.slice(prefix.length)
      const result = await this.hub.researchCommand(runId, command)
      this.json(res, 200, result)
    } catch (error) {
      this.error(res, this.normalizeError(error))
    }
  }

  private authorize(req: IncomingMessage): void {
    if (!secretMatches(req.headers[HOST_KEY_HEADER], this.config.inboundKey)) {
      throw new HostRouteError('host_unauthorized', 401)
    }
  }

  private async currentActivity(req: IncomingMessage, res: ServerResponse): Promise<void> {
    try {
      this.authorize(req)
      if (this.config.runtimeMode !== 'live') throw new HostRouteError('host_replay_read_only', 409)
      if (!this.versionCompatible()) throw new HostRouteError('host_version_incompatible', 503)
      if (req.method !== 'GET' && req.method !== 'POST') throw new HostRouteError('host_method_not_allowed', 405)
      const workspace = await this.resolveWorkspace()
      const scope = await this.activity.scope(this.config.hubBaseUrl, this.config.defaultWorkspaceCwd, workspace.id)
      if (req.method === 'GET') {
        const parameters = new URL(req.url ?? '/', 'http://localhost').searchParams
        if (parameters.size === 0) {
          return this.json(res, 200, { schema_version: 'dsh-host-activity-scope.v1', scope, observed_at: new Date().toISOString() })
        }
        if (new Set(parameters.keys()).size !== parameters.size) throw new HostRouteError('host_activity_selected_duplicate_parameter', 400)
        const selected = hostSelectedActivityRequestSchema.parse(Object.fromEntries(parameters))
        if (selected.plugin_build_hash !== PLUGIN_BUILD_HASH) throw new HostRouteError('host_activity_selected_plugin_mismatch', 409)
        const expected = deterministicIds(selected.run_id, selected.request_hash, selected.generation)
        const binding = freezeCommandBinding({ runId: selected.run_id, sessionId: selected.dsh_session_id,
          requestHash: selected.request_hash, generation: selected.generation, requestId: expected.requestId })
        const observe = await this.activity.observeSelected(scope, selected, async () => {
          const link = await this.hub.link(selected.run_id)
          if (link.run_id !== binding.runId || link.dsh_session_id !== binding.sessionId
            || link.request_hash !== binding.requestHash || link.generation !== binding.generation
            || link.upstream_identity.plugin_build_hash !== PLUGIN_BUILD_HASH) {
            throw new Error('host_activity_selected_original_binding_changed')
          }
        }, () => {
          const requested = this.cancellations.requested(binding)
          const settled = requested && this.cancellations.readyForFreshQuiescence(binding, this.ctx)
          return { requested, state: settled ? 'settled' : 'unknown', reason_code: settled
            ? 'host_activity_scoped_drain_completed' : this.cancellations.errorCode(binding) ?? 'host_activity_drain_unobserved',
            resource_witness: this.cancellations.resourceWitness(binding, this.ctx) }
        }, this.config.operationTimeoutMs)
        return this.json(res, 200, observe)
      }
      const request = hostActivityRequestSchema.parse(await readJsonBody(req, this.config.maxBodyBytes))
      const snapshot = await this.activity.snapshot(scope, request.records, async binding => {
        const link = await this.hub.link(binding.run_id)
        if (link.run_id !== binding.run_id || link.dsh_session_id !== binding.dsh_session_id
          || link.generation !== binding.generation || link.request_hash !== binding.request_hash) {
          throw new Error('host_activity_binding_mismatch')
        }
        const business = await this.hub.businessStatus(binding.run_id)
        return { businessStatus: business.status }
      }, this.config.operationTimeoutMs)
      this.json(res, 200, snapshot)
    } catch (error) { this.error(res, this.normalizeError(error)) }
  }

  private async *modelStream(options: ModelDispatchOptions, next: () => AsyncIterable<unknown>): AsyncIterable<unknown> {
    const releaseInvocation = this.activity.beginModelInvocation(options.sessionId)
    try {
      await this.activity.assertModelNotFenced(options.sessionId)
      this.terminalDrains.assertModelAdmission(options.sessionId)
      yield* guardedModelStream(options, () => this.activity.modelStream(options.sessionId, next), this.hub, PLUGIN_BUILD_HASH, this.ctx.agents, async (payload, actual) => {
        const workspace = await this.resolveWorkspace()
        const scope = await this.activity.scope(this.config.hubBaseUrl, this.config.defaultWorkspaceCwd, workspace.id)
        await consumeHarnessModel(this.hub, payload, actual, scope, PLUGIN_BUILD_HASH)
      }, async () => {
        const workspace = await this.resolveWorkspace()
        return this.activity.scope(this.config.hubBaseUrl, this.config.defaultWorkspaceCwd, workspace.id)
      }, this.config.runtimeMode === 'live'
        ? (payload, link, signal) => this.readRetainedContext(payload, link, signal) : undefined)
    } catch (error) {
      if (!(error instanceof Error) || !error.message.startsWith('host_activity_')) throw error
      yield { type: 'finish', reason: { kind: 'error', failure: {
        code: error.message.toUpperCase(), message: error.message,
      } } }
    } finally { releaseInvocation() }
  }

  private async submit(runId: string, req: IncomingMessage, res: ServerResponse): Promise<void> {
    const submit = dshSessionSubmitSchema.parse(await readJsonBody(req, this.config.maxBodyBytes))
    if (submit.run_id !== runId) throw new HostRouteError('host_run_id_mismatch', 400)
    this.activity.assertNotFenced(submit.deterministic_session_id)
    if (Date.parse(submit.deadline_at) <= Date.now()) throw new HostRouteError('host_deadline_elapsed', 408)
    this.validateRefs(submit)
    if (this.cancellations.requestedForSession(submit.deterministic_session_id)
      || this.terminalDrains.closingForSession(submit.deterministic_session_id)) {
      throw new HostRouteError('host_cancel_pending', 409)
    }
    const { correlation, duplicate } = this.correlations.admit(submit)
    if (!duplicate) {
      this.synthesisStops.delete(correlation.sessionId)
      if (this.config.runtimeMode === 'live') {
        if (this.nativeCensuses.size >= 64 && !this.nativeCensuses.has(correlation.sessionId)) {
          throw new HostRouteError('host_native_census_capacity', 503)
        }
        this.nativeCensuses.set(correlation.sessionId, { correlation, attempted: false,
          collector: new NativeConversationCensusCollector({ run_id: correlation.runId, generation: correlation.generation,
            root_session_id: correlation.sessionId, request_hash: correlation.requestHash,
            plugin_build_hash: this.config.pluginBuildHash }, this.nativeObserverInstalled) })
      }
    }
    const signal = this.deadlineSignal(submit.deadline_at)
    let inspection: Awaited<ReturnType<typeof this.ctx.sessionController.inspect>> | null = null
    try { inspection = await this.ctx.sessionController.inspect(correlation.sessionId, signal) } catch { /* absent is create */ }
    const workspace = await this.resolveWorkspace()
    this.activity.assertNotFenced(correlation.sessionId)
    if (inspection === null || !workspace.sessionIds.includes(correlation.sessionId)) {
      const created = await this.ctx.sessionController.create({
        sessionId: correlation.sessionId,
        workspaceId: workspace.id,
        ...(submit.agent_preset === null ? {} : { agentPreset: submit.agent_preset }),
      })
      if (created.sessionId !== correlation.sessionId) throw new HostRouteError('host_session_identity_changed', 502)
    }
    const accepted = dshSessionAcceptedSchema.parse({
      schema_version: 'dsh-session-accepted.v1', run_id: runId,
      dsh_session_id: correlation.sessionId, accepted_at: new Date().toISOString(),
      generation: correlation.generation,
    })
    await this.hub.accepted(accepted)
    correlation.acceptedAt = accepted.accepted_at
    if (inspection === null || !hasAcceptedPrompt(inspection, correlation.requestId)) {
      const prompt = await this.hub.prompt(runId, correlation.generation, undefined, correlation.deadlineAt)
      if (prompt.run_id !== runId || prompt.dsh_session_id !== correlation.sessionId
        || prompt.request_id !== correlation.requestId || prompt.request_hash !== correlation.requestHash
        || prompt.generation !== correlation.generation) {
        throw new HostRouteError('host_prompt_conflict', 409)
      }
      this.activity.assertNotFenced(correlation.sessionId)
      await this.ctx.sessionController.prompt({
        requestId: correlation.requestId, sessionId: correlation.sessionId,
        mode: 'queue', content: [{ type: 'text', text: prompt.prompt }],
      }, this.deadlineSignal(submit.deadline_at))
    }
    this.json(res, 202, accepted)
  }

  private validateRefs(submit: DshSessionSubmit): void {
    if (submit.workspace_ref !== 'decision-hub://workspace/default') {
      throw new HostRouteError('host_workspace_ref_unsupported', 422)
    }
    if (submit.prompt_ref !== `hub://runs/${submit.run_id}/prompts/${submit.generation}`) {
      throw new HostRouteError('host_prompt_ref_unsupported', 422)
    }
    if (!this.config.allowedPermissionRefs.has(submit.permission_ref)) {
      throw new HostRouteError('host_permission_ref_unsupported', 422)
    }
  }

  private async resolveWorkspace(): Promise<{
    id: string
    readonly sessionIds: readonly string[]
  }> {
    let workspace: Awaited<ReturnType<HostContextPublic['workspaceRegistry']['resolveByPath']>>
    try {
      workspace = await this.ctx.workspaceRegistry.resolveByPath(this.config.defaultWorkspaceCwd)
    } catch {
      throw new HostRouteError('host_workspace_resolution_failed', 503, true)
    }
    if (workspace === undefined) {
      throw new HostRouteError('host_workspace_not_registered', 503)
    }
    return workspace
  }

  private async status(runId: string, res: ServerResponse): Promise<void> {
    const correlation = await this.correlation(runId)
    const projected = await this.inspect(correlation)
    await this.maybeTerminal(correlation, projected.completion, projected.result)
    const status = correlation.terminalAt === null ? projected.status : (await this.inspect(correlation)).status
    this.json(res, 200, status)
  }

  private async result(runId: string, res: ServerResponse): Promise<void> {
    const correlation = await this.correlation(runId)
    const binding = freezeCommandBinding(correlation)
    if (correlation.terminalAt === null) {
      const projected = await this.inspect(correlation)
      if (projected.result === null) throw new HostRouteError('host_terminal_result_unavailable', 409)
      await this.maybeTerminal(correlation, projected.completion, projected.result)
    }
    // A status callback and the following result GET must retain one immutable
    // command closure. Acknowledgement must never change the turn/end selection.
    const link = await this.hub.link(runId)
    if (this.correlations.getRun(binding.runId) !== correlation || !sameCommandBinding(binding, correlation)
      || link.run_id !== binding.runId || link.dsh_session_id !== binding.sessionId
      || link.request_hash !== binding.requestHash || link.generation !== binding.generation
      || link.terminal_at === null || terminalTimeMs(link.terminal_at) !== terminalTimeMs(correlation.terminalAt)
      || !['completed', 'failed', 'cancelled'].includes(link.state)
      || link.result_ref === null || link.result_hash === null) {
      throw new HostRouteError('host_terminal_result_binding_mismatch', 409)
    }
    const cached = this.results.get(runId)
    if (cached !== undefined && this.matchesAcknowledgedResult(cached, link)) {
      this.json(res, 200, cached)
      return
    }
    // After restart, recover only the exact acknowledged native event snapshot.
    // Appended bookkeeping, another RPC, and an old generation cannot extend it.
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), this.config.operationTimeoutMs)
    try {
      const inspection = await this.ctx.sessionController.inspect(binding.sessionId, controller.signal)
      if (this.correlations.getRun(binding.runId) !== correlation || !sameCommandBinding(binding, correlation)) {
        throw new HostRouteError('host_command_binding_changed', 409)
      }
      const result = projectAcknowledgedResult(correlation, inspection, link)
      if (!this.matchesAcknowledgedResult(result, link)) {
        throw new HostRouteError('host_terminal_result_binding_mismatch', 409)
      }
      this.results.set(runId, result)
      this.json(res, 200, result)
    } catch (error) {
      if (error instanceof HostRouteError) throw error
      throw new HostRouteError('host_terminal_result_reconstruction_failed', 409)
    } finally { clearTimeout(timer) }
  }

  private matchesAcknowledgedResult(result: DshSessionResult, link: DshRunSessionLinkView): boolean {
    return matchesAcknowledgedResult(result, link)
  }

  private async quiesce(runId: string, req: IncomingMessage, res: ServerResponse): Promise<void> {
    const command = z.object({ generation: z.number().int().min(1).max(Number.MAX_SAFE_INTEGER) }).strict()
      .parse(await readJsonBody(req, this.config.maxBodyBytes))
    const correlation = await this.correlation(runId, false)
    const binding = freezeCommandBinding(correlation)
    if (command.generation !== binding.generation) throw new HostRouteError('host_terminal_drain_generation_mismatch', 409)
    const proof = await this.terminalDrains.drain(binding, 'acknowledged_terminal', this.config.operationTimeoutMs)
    // Native-only cleanup: no terminal callback, status rewrite or new submission.
    this.json(res, 200, proof)
  }

  private async cancel(runId: string, req: IncomingMessage, res: ServerResponse): Promise<void> {
    const responseDeadline = Date.now() + 4_000
    const command = z.object({
      generation: z.number().int().min(1).max(Number.MAX_SAFE_INTEGER),
      reason: z.string().min(1).max(256),
    }).strict().parse(await readJsonBody(req, this.config.maxBodyBytes))
    const known = this.correlations.getRun(runId)
    if (known !== undefined && command.generation !== known.generation) {
      throw new HostRouteError('host_cancel_generation_mismatch', 409)
    }
    const correlation = known ?? await this.cancelResponseWait(this.correlation(runId, false), responseDeadline, 'host_cancel_binding_wait_elapsed')
    if (command.generation !== correlation.generation) throw new HostRouteError('host_cancel_generation_mismatch', 409)
    if ([...this.terminalInFlight.keys()].some(key => key.startsWith(`${runId}:${correlation.generation}:`))) {
      throw new HostRouteError('host_cancel_terminal_in_flight', 409)
    }
    const binding = freezeCommandBinding(correlation)
    // For a known command install intent before freshLink's await. Unknown
    // commands are recovered without starting any SDK cancellation.
    if (correlation.terminalAt === null) {
      this.cancellations.begin(binding)
      this.clearModelStepTimer(binding.sessionId)
    }
    const link = await this.cancelResponseWait(this.hub.link(runId), responseDeadline, 'host_cancel_binding_wait_elapsed')
    if (this.correlations.getRun(runId) !== correlation || !sameCommandBinding(binding, correlation)
      || command.generation !== correlation.generation
      || link.run_id !== binding.runId || link.dsh_session_id !== binding.sessionId
      || link.generation !== binding.generation || link.request_hash !== binding.requestHash) {
      throw new HostRouteError('host_cancel_binding_mismatch', 409)
    }
    if (correlation.terminalAt !== null || link.terminal_at !== null) {
      this.cancellations.discardUnstarted(binding)
      correlation.terminalAt = link.terminal_at ?? correlation.terminalAt
      try {
        await this.cancelResponseWait(this.terminalDrains.drain(binding, 'acknowledged_terminal', this.config.operationTimeoutMs), responseDeadline)
        const projected = await this.cancelResponseWait(this.inspect(correlation, Math.max(1, responseDeadline - Date.now())), responseDeadline)
        return this.json(res, 202, projected.status)
      } catch (error) {
        if (!(error instanceof HostRouteError && error.code === 'host_cancel_response_pending')) throw error
        if (this.correlations.getRun(runId) !== correlation || !sameCommandBinding(binding, correlation)) {
          throw new HostRouteError('host_cancel_binding_mismatch', 409)
        }
        return this.json(res, 202, this.pendingCancelStatus(correlation))
      }
    }
    this.activity.cancelCommand(binding)
    const stopping = this.stopCancelledCommand(correlation)
    try {
      await this.cancelResponseWait(stopping, responseDeadline)
      if (this.correlations.getRun(runId) !== correlation || !sameCommandBinding(binding, correlation)) {
        throw new HostRouteError('host_cancel_binding_mismatch', 409)
      }
      const projected = await this.cancelResponseWait(this.inspect(correlation, Math.max(1, responseDeadline - Date.now()), true), responseDeadline)
      // Physical confirmation precedes HTTP reply; Hub callback is independent.
      this.json(res, 202, projected.status)
    } catch (error) {
      if (this.correlations.getRun(runId) !== correlation || !sameCommandBinding(binding, correlation)) {
        throw new HostRouteError('host_cancel_binding_mismatch', 409)
      }
      if (!(error instanceof HostRouteError && error.code === 'host_cancel_response_pending')) {
        throw new HostRouteError(this.cancellations.errorCode(binding) ?? 'host_cancel_pending', 503)
      }
      // Only this already-authenticated immutable command gets a pending reply.
      this.json(res, 202, this.pendingCancelStatus(correlation))
    }
  }

  private async cancelResponseWait<T>(work: Promise<T>, deadline: number, code = 'host_cancel_response_pending'): Promise<T> {
    const remaining = deadline - Date.now()
    if (remaining <= 0) {
      void work.catch(() => undefined)
      throw new HostRouteError(code, 503, true)
    }
    let timer: ReturnType<typeof setTimeout> | undefined
    const elapsed = new Promise<never>((_resolve, reject) => {
      timer = setTimeout(() => reject(new HostRouteError(code, 503, true)), remaining)
    })
    try {
      const result = await Promise.race([work, elapsed])
      if (Date.now() > deadline) throw new HostRouteError(code, 503, true)
      return result
    } finally { clearTimeout(timer) }
  }

  private pendingCancelStatus(correlation: Correlation): DshSessionStatus {
    return dshSessionStatusSchema.parse({
      schema_version: 'dsh-session-status.v1', run_id: correlation.runId,
      dsh_session_id: correlation.sessionId, state: 'idle', generation: correlation.generation,
      last_seq: correlation.lastSeq, observed_at: new Date().toISOString(), error_code: 'host_cancel_pending',
      model_step_timeout_ms: correlation.modelStepTimeoutMs,
      model_step_timeout_source: correlation.modelStepTimeoutSource,
    })
  }

  private stopCancelledCommand(correlation: Correlation): Promise<void> {
    const binding = freezeCommandBinding(correlation)
    const key = `${binding.runId}:${binding.sessionId}:${binding.generation}:${binding.requestHash}`
    const existing = this.cancelStops.get(key)
    if (existing !== undefined) return existing
    const current = () => this.correlations.getRun(binding.runId) === correlation
      && sameCommandBinding(binding, correlation) && this.cancellations.requested(binding)
    const stopping = Promise.resolve().then(async () => {
      if (!current()) throw new HostRouteError('host_cancel_binding_mismatch', 409)
      await this.cancellations.stop(this.ctx, binding, this.config.operationTimeoutMs)
      if (!current()) throw new HostRouteError('host_cancel_binding_mismatch', 409)
    })
    this.cancelStops.set(key, stopping)
    // The same resource operation completes after a pending HTTP reply. Every
    // projection/callback re-reads native quiet state and retains original CAS.
    void stopping.then(async () => {
      if (current()) await this.reconcileSession(binding.sessionId)
    }).catch(error => {
      this.ctx.logger.warn(`decision-hub cancellation remains unconfirmed: ${safeErrorMessage(error)}`)
    }).finally(() => {
      if (this.cancelStops.get(key) === stopping) this.cancelStops.delete(key)
    })
    return stopping
  }

  private async correlation(runId: string, restoreCancellation = true): Promise<Correlation> {
    const local = this.correlations.getRun(runId)
    if (local !== undefined) return local
    try {
      const link = await this.hub.link(runId)
      const concurrent = this.correlations.getRun(runId)
      if (concurrent !== undefined) return concurrent
      const recovered = this.correlations.recover(link)
      if (restoreCancellation && recovered.terminalAt === null) {
        const binding = freezeCommandBinding(recovered)
        const business = await this.hub.businessStatus(runId)
        if (this.correlations.getRun(runId) !== recovered || !sameCommandBinding(binding, recovered)) {
          throw new HostRouteError('host_command_binding_changed', 409)
        }
        if (business.status === 'cancelled') this.restoreCancelledIntent(recovered)
      }
      return recovered
    } catch (error) {
      if (error instanceof HubClientError && error.code === 'host_hub_http_404') {
        throw new HostRouteError('host_run_not_found', 404)
      }
      throw error
    }
  }

  private restoreCancelledIntent(correlation: Correlation): void {
    const binding = freezeCommandBinding(correlation)
    this.cancellations.begin(binding)
    this.activity.cancelCommand(binding)
    this.clearModelStepTimer(correlation.sessionId)
    // Restore only authoritative business intent; perform a fresh actual SDK
    // drain. A previous boot's quiet/aborted projection is never reused.
    void this.cancellations.stop(this.ctx, binding, this.config.operationTimeoutMs).catch(error => {
      this.ctx.logger.warn(`decision-hub cancellation remains unconfirmed: ${safeErrorMessage(error)}`)
    })
  }

  private async inspect(correlation: Correlation, timeoutMs = this.config.operationTimeoutMs, cancellationReply = false): Promise<ReturnType<typeof projectInspection>> {
    const binding = freezeCommandBinding(correlation)
    if (correlation.terminalAt !== null) {
      const link = await this.hub.link(binding.runId)
      if (this.correlations.getRun(binding.runId) !== correlation || !sameCommandBinding(binding, correlation)) {
        throw new HostRouteError('host_command_binding_changed', 409)
      }
      return { status: projectAcknowledgedStatus(correlation, link), completion: null, result: null }
    }
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), timeoutMs)
    try {
      let inspection = await this.ctx.sessionController.inspect(correlation.sessionId, controller.signal)
      // Existing acknowledged terminal generations retain their original turn semantics.
      const commandLifecycle = correlation.terminalAt === null || cancellationReply
      const delegated = commandLifecycle ? commandDelegations(inspection, correlation.requestId) : null
      let activity: CommandActivity | undefined
      if (delegated !== null && !delegated.unresolved && delegated.childIds.length + delegated.jobIds.length > 0) {
        activity = await this.commandActivity(correlation, delegated.childIds, controller.signal)
        // The fresh event cursor must be covered by the official baseline before it can settle.
        inspection = await this.ctx.sessionController.inspect(correlation.sessionId, controller.signal)
      }
      let ownerCancellation = commandLifecycle && this.cancellations.requested(binding)
      const hasAbortedEnd = inspection.events.some(event => event.type === 'turn/end'
        && typeof event.data.reason === 'object' && event.data.reason !== null
        && (event.data.reason as { kind?: unknown }).kind === 'aborted')
      const quiet = commandLifecycle && (ownerCancellation || hasAbortedEnd)
        && (!ownerCancellation || this.cancellations.readyForFreshQuiescence(correlation, this.ctx))
        ? await readCommandQuiescence(this.ctx, this.ctx.sessionController, correlation.sessionId, controller.signal) : null
      if (this.correlations.getRun(binding.runId) !== correlation || !sameCommandBinding(binding, correlation)) {
        throw new HostRouteError('host_command_binding_changed', 409)
      }
      if (correlation.terminalAt !== null) return await this.inspect(correlation, timeoutMs, cancellationReply)
      ownerCancellation = commandLifecycle && this.cancellations.requested(binding)
      const currentSeq = inspection.events.reduce((seq, event) => Math.max(seq, event.seq), 0)
      const projected = projectInspection(correlation, inspection, commandLifecycle ? {
        commandLifecycle: true, ...(activity === undefined ? {} : { activity }),
        ...(ownerCancellation ? { ownerCancellation: quiet !== null && quiet.lastSeq === currentSeq
          && this.cancellations.readyForFreshQuiescence(binding, this.ctx)
          && !this.activity.hasLineageModelStreams([binding.sessionId, ...quiet.descendantIds]) ? { pending: false as const, observedAt: new Date().toISOString() } : { pending: true as const } } : {}),
        abortedQuiescent: quiet !== null && quiet.lastSeq === currentSeq
          && !this.activity.hasLineageModelStreams([binding.sessionId, ...quiet.descendantIds]),
      } : undefined)
      correlation.state = projected.status.state
      correlation.lastSeq = projected.status.last_seq
      correlation.errorCode = projected.status.error_code
      if (['completed', 'failed', 'cancelled'].includes(projected.status.state)) {
        this.clearModelStepTimer(correlation.sessionId)
      }
      return projected
    } finally { clearTimeout(timer) }
  }

  private async commandActivity(correlation: Correlation, childIds: readonly string[], signal: AbortSignal): Promise<CommandActivity | undefined> {
    const control = this.ctx.sessionController.control
    const parent = this.ctx.agents?.get(correlation.sessionId)
    if (control === undefined || parent?.id !== correlation.sessionId
      || (parent.status !== 'idle' && parent.status !== 'running') || childIds.length > 64) return undefined
    // Only declared child ids are inspected; no Host-wide session census or activation.
    for (const id of childIds) {
      let child: { meta: { id: string; parentSession?: string }; events: SessionEventLike[] }
      try { child = await this.ctx.sessionController.inspect(id, signal) } catch { return undefined }
      if (child.meta.id !== id || child.meta.parentSession !== correlation.sessionId) return undefined
      const live = this.ctx.agents?.get(id)
      if (live !== undefined && (live.id !== id || live.status !== 'idle')) return undefined
    }
    const iterator = control.call(this.ctx.sessionController, signal)[Symbol.asyncIterator]()
    try {
      const first = await iterator.next()
      if (first.done || first.value.type !== 'baseline' || !first.value.value) return undefined
      const { queues, jobs, projections } = first.value.value
      const parentSeq = projections?.[correlation.sessionId]?.asOfSeq
      if (!Number.isSafeInteger(parentSeq) || (parentSeq ?? -1) < 0) return undefined
      let queueCount = 0
      let activeJobCount = 0
      for (const id of [correlation.sessionId, ...childIds]) {
        const queued = queues[id]
        const ownedJobs = jobs[id]
        // Settled child Agents may already have left the live control census.
        if (id === correlation.sessionId && (!Array.isArray(queued) || !Array.isArray(ownedJobs))) return undefined
        if (queued !== undefined && !Array.isArray(queued)) return undefined
        if (ownedJobs !== undefined && (!Array.isArray(ownedJobs) || ownedJobs.some(job =>
          !['running', 'stopping', 'completed', 'killed', 'failed'].includes(job.status)))) return undefined
        queueCount += queued?.length ?? 0
        activeJobCount += ownedJobs?.filter(job => job.status === 'running' || job.status === 'stopping').length ?? 0
      }
      const current = this.ctx.agents?.get(correlation.sessionId)
      if (current?.id !== correlation.sessionId || (current.status !== 'idle' && current.status !== 'running')) return undefined
      return { parentSeq: parentSeq!, parentRunning: current.status === 'running', queueCount, activeJobCount }
    } catch { return undefined } finally { await iterator.return?.() }
  }

  private async reconcileSession(sessionId: string): Promise<void> {
    const correlation = this.correlations.getSession(sessionId)
    if (correlation === undefined) return
    try {
      const projected = await this.inspect(correlation)
      await this.maybeTerminal(correlation, projected.completion, projected.result)
    } catch (error) {
      this.ctx.logger.warn(`decision-hub terminal reconciliation failed: ${safeErrorMessage(error)}`)
    }
  }

  /**
   * Enforce the canonical per-model-step budget using only public DSH seams.
   * The timer is Host-owned; DSH remains the owner of the Agent Loop and
   * emits the eventual terminal event after the cancel request is accepted.
   */
  private onSessionEvent(sessionId: string, event: SessionEventLike): void {
    const correlation = this.correlations.getSession(sessionId)
    if (correlation === undefined) return
    if (event.type === 'tool/result' || event.type === 'tool/call-result') {
      void this.stopAfterAcceptedSynthesis(sessionId)
      return
    }
    if (event.type === 'step/start') {
      this.clearModelStepTimer(sessionId)
      if (correlation.modelStepTimeoutTriggered) return
      const timeoutMs = correlation.modelStepTimeoutMs
      if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) return
      const timer = setTimeout(() => {
        this.modelStepTimers.delete(sessionId)
        // Preserve this reason before cancellation causes DSH to emit an
        // aborted/user-shaped turn event. session-result.ts maps it to a
        // failed dsh_model_step_timeout completion.
        correlation.modelStepTimeoutTriggered = true
        correlation.errorCode = 'dsh_model_step_timeout'
        try {
          void Promise.resolve(this.ctx.sessionController.cancel({ sessionId }))
            .catch(error => this.ctx.logger.warn(`decision-hub model-step watchdog cancel failed: ${safeErrorMessage(error)}`))
        } catch (error) {
          this.ctx.logger.warn(`decision-hub model-step watchdog cancel failed: ${safeErrorMessage(error)}`)
        }
      }, timeoutMs)
      this.modelStepTimers.set(sessionId, timer)
      return
    }
    if (event.type === 'step/end' || event.type === 'turn/end') {
      this.clearModelStepTimer(sessionId)
      if (event.type === 'turn/end') void this.reconcileSession(sessionId)
    }
  }

  /**
   * End the model turn once the validated synthesis Tool result is durable.
   * The synthesis object is the product result; asking the provider for a
   * trailing prose response adds latency and can turn a successful run into a
   * deadline failure when a compatible endpoint returns an empty final step.
   */
  private async stopAfterAcceptedSynthesis(sessionId: string): Promise<void> {
    if (this.synthesisStops.has(sessionId)) return
    const correlation = this.correlations.getSession(sessionId)
    if (correlation === undefined) return
    try {
      const inspection = await this.ctx.sessionController.inspect(sessionId)
      if (!hasAcceptedSynthesisAfterPrompt(inspection, correlation.requestId)) return
      const delegated = commandDelegations(inspection, correlation.requestId)
      if (delegated.unresolved) return
      if (delegated.childIds.length + delegated.jobIds.length > 0) {
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), this.config.operationTimeoutMs)
        try {
          const activity = await this.commandActivity(correlation, delegated.childIds, controller.signal)
          const latest = await this.ctx.sessionController.inspect(sessionId, controller.signal)
          const lastSeq = latest.events.reduce((value, event) => Math.max(value, event.seq), 0)
          if (activity === undefined || activity.queueCount > 0 || activity.activeJobCount > 0
            || activity.parentSeq < lastSeq || commandDelegations(latest, correlation.requestId).unresolved
            || !hasAcceptedSynthesisAfterPrompt(latest, correlation.requestId)) return
        } finally { clearTimeout(timer) }
      }
      this.synthesisStops.add(sessionId)
      this.clearModelStepTimer(sessionId)
      await Promise.resolve(this.ctx.sessionController.cancel({ sessionId }))
    } catch (error) {
      this.synthesisStops.delete(sessionId)
      this.ctx.logger.warn(`decision-hub synthesis stop failed: ${safeErrorMessage(error)}`)
    }
  }

  private clearModelStepTimer(sessionId: string): void {
    const timer = this.modelStepTimers.get(sessionId)
    if (timer !== undefined) {
      clearTimeout(timer)
      this.modelStepTimers.delete(sessionId)
    }
  }

  private async retainedPreStep(payload: { agent: ModelAgentLineage; messages: import('@deepseek-ai/dsh-session').UserMessage[];
    turn: number; step: number; signal: AbortSignal }, next: () => Promise<PreStepDecisionPublic>): Promise<PreStepDecisionPublic> {
    const decision = await next()
    if (decision.kind === 'reject' || this.config.runtimeMode !== 'live') return decision
    const agent = payload.agent, correlation = this.correlations.getSession(agent.id)
    if (!correlation || agent.session?.header?.parentSession !== undefined) return decision
    payload.signal.throwIfAborted()
    const binding = freezeCommandBinding(correlation)
    const preStepBudget = managedPreStepBudgetMs(correlation.modelStepTimeoutMs, correlation.deadlineAt, this.config.operationTimeoutMs)
    const controller = new AbortController()
    const stop = () => controller.abort(payload.signal.reason)
    payload.signal.addEventListener('abort', stop, { once: true })
    let expiresAt = Date.now() + preStepBudget
    let timer = setTimeout(() => controller.abort(), preStepBudget)
    const current = () => {
      controller.signal.throwIfAborted()
      if (Date.now() >= expiresAt || this.correlations.getRun(binding.runId) !== correlation || !sameCommandBinding(binding, correlation)
        || this.ctx.agents?.get(agent.id) !== agent || agent.session?.header === undefined
        || agent.session.header.parentSession !== undefined || this.cancellations.requested(binding)
        || this.terminalDrains.closingForSession(agent.id) || correlation.terminalAt !== null) {
        throw new HubClientError('research_provider_native_context_invalid', false)
      }
      this.activity.assertNotFenced(binding.sessionId)
    }
    const bounded = async <T>(work: () => Promise<T>): Promise<T> => {
      current()
      let abort!: () => void
      const cancelled = new Promise<never>((_resolve, reject) => {
        abort = () => reject(new HubClientError('research_provider_native_context_invalid', false))
        controller.signal.addEventListener('abort', abort, { once: true })
      })
      try { return await Promise.race([work(), cancelled]) }
      finally { controller.signal.removeEventListener('abort', abort) }
    }
    try {
      current()
      const link = await bounded(() => this.hub.linkBySession(binding.sessionId, controller.signal, correlation.deadlineAt))
      current()
      if (link.harness_required === true) return decision
      if (link.run_id !== binding.runId || link.dsh_session_id !== binding.sessionId || link.request_hash !== binding.requestHash
        || link.generation !== binding.generation || link.terminal_at !== null || !['admitted', 'running', 'idle'].includes(link.state)
        || link.upstream_identity.source_commit !== this.config.sourceCommit || link.upstream_identity.source_version !== this.config.sourceVersion
        || link.upstream_identity.plugin_build_hash !== this.config.pluginBuildHash || link.deadline_at === null) {
        throw new HubClientError('research_provider_native_context_invalid', false)
      }
      const remaining = Date.parse(link.deadline_at) - Date.now()
      if (!Number.isFinite(remaining) || remaining <= 0) throw new HubClientError('dsh_provider_input_deadline_elapsed', false)
      expiresAt = Math.min(expiresAt, Date.parse(link.deadline_at))
      clearTimeout(timer); timer = setTimeout(() => controller.abort(), Math.max(1, expiresAt - Date.now()))
      const original = censusAgent(agent)
      if (!original) throw new HubClientError('research_provider_native_context_invalid', false)
      const actual = original.session.events
      const nativePrompt = actual.some(event => event.type === 'user/message'
        && event.data.source !== null && typeof event.data.source === 'object'
        && (event.data.source as Record<string, unknown>).kind === 'user'
        && (event.data.source as Record<string, unknown>).rpcId === binding.requestId)
      if (!nativePrompt) {
        // The first pre-step owns the real claimed RPC message, but the SDK has
        // not appended it yet. Authenticate its full bytes without inventing seq.
        if (binding.generation !== 1 || actual.some(event => event.type === 'step/start')) {
          throw new HubClientError('research_provider_native_context_invalid', false)
        }
        const prompt = await bounded(() => this.hub.prompt(binding.runId, binding.generation, controller.signal, link.deadline_at))
        current()
        const claimed = decision.messages.filter(message => message.source.kind === 'user'
          && 'rpcId' in message.source && message.source.rpcId === binding.requestId)
        if (prompt.run_id !== binding.runId || prompt.dsh_session_id !== binding.sessionId || prompt.request_id !== binding.requestId
          || prompt.request_hash !== binding.requestHash || prompt.generation !== binding.generation || claimed.length !== 1
          || providerCanonicalJson(claimed[0]!.content) !== providerCanonicalJson([{ type: 'text', text: prompt.prompt }])) {
          throw new HubClientError('research_provider_native_context_invalid', false)
        }
        return decision
      }
      const context = await bounded(() => this.readSynthesisReviewContext(agent, `research-request:${binding.runId}`,
        controller.signal, link, expiresAt - Date.now()))
      current()
      const message = makeRetainedRootContextMessage(context, this.config.pluginBuildHash)
      if (typeof agent.session?.deriveMessages === 'function'
        && canReuseRetainedRootContextMessage(context, message, agent.session.deriveMessages())) {
        current()
        return decision
      }
      current()
      return { ...decision, messages: [...decision.messages, message] }
    } finally { clearTimeout(timer); controller.abort(); payload.signal.removeEventListener('abort', stop) }
  }

  private observeCensusAgent(agent: ModelAgentLineage, disposed: boolean): void {
    for (const capture of this.nativeCensuses.values()) {
      try {
        const original = censusAgent(agent)
        if (original) {
          if (disposed) capture.collector.disposed(original)
          else capture.collector.created(original)
        } else if (agent.id === capture.correlation.sessionId) capture.collector.unknown('native_registry_observer_unavailable')
      } catch { capture.collector.unknown('native_lifecycle_observation_failed') }
    }
  }

  /** Observation failure never rewrites or blocks the original terminal. */
  private async retainNativeCensus(correlation: Correlation): Promise<void> {
    const capture = this.nativeCensuses.get(correlation.sessionId)
    if (!capture || capture.correlation !== correlation || capture.attempted || this.config.runtimeMode !== 'live') return
    capture.attempted = true
    let configured: number
    try { configured = this.hub.modelBindingBudgetMs() }
    catch { this.ctx.logger.warn('decision-hub native census unavailable: dsh_native_census_budget_invalid'); return }
    const started = Date.now()
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), configured)
    const cancelWatch = setInterval(() => {
      if (this.correlations.getRun(correlation.runId) !== correlation || this.cancellations.requested(correlation)) controller.abort()
    }, 25)
    try {
      const link = await this.hub.linkBySession(correlation.sessionId, controller.signal)
      if (link.harness_required === true) return
      if (this.correlations.getRun(correlation.runId) !== correlation || link.run_id !== correlation.runId
        || link.dsh_session_id !== correlation.sessionId || link.generation !== correlation.generation
        || link.request_hash !== correlation.requestHash
        || link.upstream_identity.source_commit !== this.config.sourceCommit
        || link.upstream_identity.source_version !== this.config.sourceVersion
        || link.upstream_identity.plugin_build_hash !== this.config.pluginBuildHash
        || link.terminal_at !== null || link.deadline_at === null || this.cancellations.requested(correlation)) {
        throw new HubClientError('dsh_native_census_binding_invalid', false)
      }
      const deadline = Date.parse(link.deadline_at)
      const remaining = deadline - Date.now()
      if (!Number.isFinite(deadline) || remaining < 1) throw new HubClientError('dsh_native_census_deadline_elapsed', false)
      const root = censusAgent(this.ctx.agents?.get(correlation.sessionId))
      if (root) capture.collector.finalizeRoot(root)
      else capture.collector.unknown('native_root_terminal_unavailable')
      const payload = capture.collector.snapshot()
      await this.hub.recordNativeConversationCensus(payload,
        AbortSignal.any([controller.signal, this.deadlineSignal(link.deadline_at)]),
        Math.min(configured - (Date.now() - started), deadline - Date.now()))
      if (this.correlations.getRun(correlation.runId) !== correlation || this.cancellations.requested(correlation)) {
        throw new HubClientError('dsh_native_census_binding_changed', false)
      }
    } catch (error) {
      const code = error instanceof HubClientError && /^dsh_native_census_[a-z_]+$/.test(error.code)
        ? error.code : 'dsh_native_census_recording_refused'
      this.ctx.logger.warn(`decision-hub native census unavailable: ${code}`)
    } finally { clearTimeout(timer); clearInterval(cancelWatch); controller.abort() }
  }

  private async maybeTerminal(correlation: Correlation, completion: ReturnType<typeof projectInspection>['completion'], result: DshSessionResult | null): Promise<void> {
    if (correlation.terminalAt !== null) return
    const binding = freezeCommandBinding(correlation)
    const failureKey = `${binding.runId}:${binding.generation}:${binding.requestHash}`
    const pendingFailure = this.pendingFailures.get(failureKey)
    if (pendingFailure !== undefined && !this.cancellations.requested(binding)) completion = structuredClone(pendingFailure)
    if (completion === null) return
    if (completion.run_id !== binding.runId || completion.dsh_session_id !== binding.sessionId
      || completion.generation !== binding.generation || this.correlations.getRun(binding.runId) !== correlation) return
    const ownerCancellation = this.cancellations.requested(correlation)
    if (ownerCancellation && (completion.terminal_status !== 'cancelled'
      || !this.cancellations.readyForFreshQuiescence(correlation, this.ctx))) return
    if (completion.terminal_status === 'cancelled') {
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), this.config.operationTimeoutMs)
      try {
        const quiet = await readCommandQuiescence(this.ctx, this.ctx.sessionController, correlation.sessionId, controller.signal)
        if (quiet === null || quiet.lastSeq !== completion.last_seq
          || this.activity.hasLineageModelStreams([binding.sessionId, ...quiet.descendantIds])) return
        if (this.cancellations.requested(correlation)
          && !this.cancellations.readyForFreshQuiescence(correlation, this.ctx)) return
      } finally { clearTimeout(timer); controller.abort() }
    }
    if (correlation.terminalAt !== null || !sameCommandBinding(binding, correlation)
      || this.correlations.getRun(binding.runId) !== correlation
      || (this.cancellations.requested(binding) && completion.terminal_status !== 'cancelled')) return
    if (result !== null) this.results.set(correlation.runId, result)
    // last_seq can advance when DSH appends bookkeeping events after
    // turn/end. It is not terminal identity. A Run generation has exactly one
    // terminal callback; keeping the key stable prevents event/status/result
    // races from issuing a second callback for the same terminal state.
    const key = `${correlation.runId}:${completion.generation}:${completion.terminal_status}`
    if (this.terminalSent.has(key)) return
    const existing = this.terminalInFlight.get(key)
    if (existing !== undefined) return await existing
    // Coalesce the entire failure-drain + callback, preserving the original cause.
    const frozen = structuredClone(completion)
    if (frozen.terminal_status === 'failed' && !this.pendingFailures.has(failureKey)) {
      if (this.pendingFailures.size >= 256) throw new HostRouteError('host_terminal_drain_capacity', 503)
      this.pendingFailures.set(failureKey, structuredClone(frozen))
    }
    const task = Promise.resolve().then(async () => {
      if (frozen.terminal_status === 'failed') {
        const quiet = await this.terminalDrains.drain(binding, 'before_failed_terminal', this.config.operationTimeoutMs)
        if (this.cancellations.requested(binding) || this.correlations.getRun(binding.runId) !== correlation
          || !sameCommandBinding(binding, correlation)) throw new HostRouteError('host_terminal_drain_binding_changed', 409)
        frozen.last_seq = Math.max(frozen.last_seq, quiet.last_seq)
      }
      await this.retainNativeCensus(correlation)
      await this.hub.terminal(frozen)
    }).then(() => {
      this.pendingFailures.delete(failureKey)
      this.terminalSent.add(key)
      if (this.correlations.getRun(binding.runId) === correlation && sameCommandBinding(binding, correlation)) {
        correlation.terminalAt = frozen.completed_at
        correlation.state = frozen.terminal_status
        correlation.lastSeq = frozen.last_seq
        correlation.errorCode = frozen.error?.code ?? null
        if (this.nativeCensuses.get(correlation.sessionId)?.correlation === correlation) this.nativeCensuses.delete(correlation.sessionId)
      }
    })
    this.terminalInFlight.set(key, task)
    try {
      await task
    } finally {
      if (this.terminalInFlight.get(key) === task) this.terminalInFlight.delete(key)
    }
  }

  private async onStatus(sessionId: string, running: boolean): Promise<void> {
    const correlation = this.correlations.getSession(sessionId)
    if (correlation === undefined || correlation.terminalAt !== null) return
    if (!running) this.clearModelStepTimer(sessionId)
    correlation.state = running ? 'running' : 'idle'
    const status = dshSessionStatusSchema.parse({
      schema_version: 'dsh-session-status.v1', run_id: correlation.runId,
      dsh_session_id: correlation.sessionId, state: correlation.state,
      generation: correlation.generation, last_seq: correlation.lastSeq,
      observed_at: new Date().toISOString(), error_code: correlation.errorCode,
      model_step_timeout_ms: correlation.modelStepTimeoutMs,
      model_step_timeout_source: correlation.modelStepTimeoutSource,
    })
    try {
      await this.hub.status(status)
    } catch (error) {
      this.ctx.logger.warn(`decision-hub status callback failed: ${safeErrorMessage(error)}`)
    }
    if (!running) await this.reconcileSession(sessionId)
  }

  private onError(sessionId: string, _message: string): void {
    const correlation = this.correlations.getSession(sessionId)
    if (correlation === undefined) return
    // DSH may emit a late transport/session error after it has already
    // appended a terminal turn event (for example when a provider closes an
    // empty trailing response). Preserve the authoritative projected terminal
    // state instead of relabelling a completed result as an unknown failure.
    if (['completed', 'failed', 'cancelled'].includes(correlation.state)) return
    correlation.state = 'unknown'
    correlation.errorCode = 'dsh_session_error'
    void this.reconcileSession(sessionId)
  }

  private deadlineSignal(deadlineAt: string): AbortSignal {
    const remaining = Math.min(this.config.operationTimeoutMs, Date.parse(deadlineAt) - Date.now())
    if (remaining <= 0) throw new HostRouteError('host_deadline_elapsed', 408)
    return AbortSignal.timeout(remaining)
  }

  private normalizeError(error: unknown): HostRouteError {
    if (error instanceof HostRouteError) return error
    if (error instanceof BodyReadError) {
      const status = error.code === 'host_body_too_large' ? 413 : error.code === 'host_content_type_invalid' ? 415 : 400
      return new HostRouteError(error.code, status)
    }
    if (error instanceof ZodError) return new HostRouteError('host_contract_invalid', 422)
    if (error instanceof HubClientError) return new HostRouteError(error.code, error.retryable ? 503 : 502, error.retryable)
    if (error instanceof Error && error.message.startsWith('host_')) return new HostRouteError(error.message, 409)
    if (error instanceof DOMException && error.name === 'TimeoutError') return new HostRouteError('host_deadline_elapsed', 408, true)
    this.ctx.logger.warn(`decision-hub route failed: ${safeErrorMessage(error)}`)
    return new HostRouteError('host_internal_error', 500)
  }

  private error(res: ServerResponse, error: HostRouteError): void {
    this.json(res, error.status, { error: { code: error.code, message: error.code, retryable: error.retryable } })
  }

  private json(res: ServerResponse, status: number, body: unknown): void {
    if (res.headersSent) return
    res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
    res.end(JSON.stringify(body))
  }
}
