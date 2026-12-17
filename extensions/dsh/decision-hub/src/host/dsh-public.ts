import type { IncomingMessage, ServerResponse } from 'node:http'
import type { CancellationServices } from './command-cancellation.js'

export interface SessionEventLike {
  type: string
  seq: number
  time: number
  data: Record<string, unknown>
}

export interface SessionControllerPublic {
  /** Optional so older SDK/Fake clients fail closed for activity readback. */
  list?(request: Record<string, never>, signal: AbortSignal): Promise<{ items: SessionSummaryPublic[] }>
  control?(signal: AbortSignal): AsyncIterable<SessionControlFramePublic>
  create(request: {
    sessionId: string
    workspaceId?: string
    cwd?: string
    agentPreset?: string
  }): Promise<{ sessionId: string; agentPreset?: string }>
  prompt(request: {
    requestId: string
    sessionId: string
    mode: 'queue'
    content: readonly [{ type: 'text'; text: string }]
  }, signal: AbortSignal): Promise<{ accepted: true }>
  cancel(request: { sessionId: string }): { accepted: true } | Promise<{ accepted: true }>
  inspect(sessionId: string, signal?: AbortSignal): Promise<{
    meta: { id: string; createdAt?: number; parentSession?: string }
    events: SessionEventLike[]
  }>
}

export interface SessionSummaryPublic {
  sessionId: string
  running: boolean
  parentSessionId?: string
  cwd?: string
}

export interface SessionControlFramePublic {
  type: string
  value?: {
    queues: Readonly<Record<string, readonly unknown[]>>
    jobs: Readonly<Record<string, readonly { status: string; id?: string }[]>>
    projections?: Readonly<Record<string, { asOfSeq: number }>>
  }
}

export interface WorkspaceRegistryPublic {
  resolveByPath(path: string): Promise<{
    id: string
    readonly sessionIds: readonly string[]
  } | undefined>
}

export interface WebServerPublic {
  register(route: {
    kind: 'exact' | 'prefix'
    path: string
    handler: (req: IncomingMessage, res: ServerResponse) => void | Promise<void>
  }): () => void
}

export interface ConnectionPublic {
  fetch: {
    register(route: {
      path: string
      methods: readonly ('GET' | 'HEAD')[]
      fetch: (request: Request) => Promise<Response>
    }): () => Promise<void>
  }
}

export interface HostContextPublic {
  /** Optional official services, acquired through Cordis get at the runtime boundary. */
  get?<K extends keyof CancellationServices>(name: K): CancellationServices[K] | undefined
  agents?: { get(id: string): ModelAgentLineage | undefined }
  webServer: WebServerPublic
  connection: ConnectionPublic
  sessionController: SessionControllerPublic
  workspaceRegistry: WorkspaceRegistryPublic
  on(event: 'api-session/status', listener: (sessionId: string, running: boolean) => void): () => void
  on(event: 'api-session/error', listener: (sessionId: string, message: string) => void): () => void
  on(event: 'agent/pre-step', listener: (payload: { agent: ModelAgentLineage; messages: import('@deepseek-ai/dsh-session').UserMessage[];
    turn: number; step: number; signal: AbortSignal }, next: () => Promise<PreStepDecisionPublic>) => Promise<PreStepDecisionPublic>): () => void
  on(event: 'agent/created' | 'agent/disposed', listener: (payload: { readonly agent: ModelAgentLineage }) => void): () => void
  on(event: 'subagent/start', listener: (info: { readonly id: string; readonly local: boolean }) => void): () => void
  on(event: 'session/event', listener: (session: NativeSessionPublic, event: SessionEventLike) => void): () => void
  on(event: 'llm/stream', listener: (options: ModelDispatchOptions, next: () => AsyncIterable<unknown>) => AsyncIterable<unknown>): () => void
  logger: {
    info(message: string): void
    warn(message: string | Error): void
    error(message: string | Error): void
  }
}

export interface ModelAgentLineage {
  readonly id: string
  readonly status?: 'idle' | 'running'
  readonly session?: NativeSessionPublic
}

export type PreStepDecisionPublic = { kind: 'reject' } | { kind: 'enter';
  messages: import('@deepseek-ai/dsh-session').UserMessage[]; startsRequestSeries?: true }

/** Optional fields keep old clients uncertain; only full official objects qualify. */
export interface NativeSessionPublic {
  readonly id?: string
  readonly header?: { readonly parentSession?: string; readonly seedLength?: number }
  readonly firstLiveSeq?: number
  readonly seq?: number
  readonly events?: readonly SessionEventLike[]
  deriveMessages?(): import('@deepseek-ai/dsh-llm').Message[]
}

/** Public DSH GenerateOptions fields used for conversation controls. */
export interface ModelDispatchOptions {
  /** Public GenerateOptions model-facing bytes, read only for opted-in Harness. */
  messages?: import('@deepseek-ai/dsh-llm').GenerateOptions['messages']
  system?: import('@deepseek-ai/dsh-llm').GenerateOptions['system']
  tools?: import('@deepseek-ai/dsh-llm').GenerateOptions['tools']
  sessionId?: string
  purpose?: 'compaction' | 'session-title'
  provider: string
  model: string
  reasoningEffort?: string
  temperature?: number
  maxTokens?: number
  stop?: string[]
  signal?: AbortSignal
}
