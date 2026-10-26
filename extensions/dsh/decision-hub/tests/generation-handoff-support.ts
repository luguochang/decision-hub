// Synthetic boundary IO; native Session, projection, Bridge and verifier are real.
import type * as SessionSdk from '@deepseek-ai/dsh-session'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { childAttributesFixture, build, modelBinding } from './retained-context-child-attributes-support.js'
import { deterministicIds } from '../src/host/session-correlation.js'
import { DecisionHubHostBridge } from '../src/host/bridge.js'
import { makeRetainedRootContextMessage, verifyRetainedRootContext } from '../src/host/retained-context.js'
const sdk = process.env.DSH_SESSION_ENTRY ?? resolve(import.meta.dirname,
  '../../../../.cache/dsh-upstream/source/packages/core/session/lib/index.js')
const { Session } = await import(pathToFileURL(sdk).href) as typeof SessionSdk
export { build }

export async function generationFixture() {
  const fixture = await childAttributesFixture()
  const seed = fixture.context.events.map(row => row.type === 'user/message' ? { ...row, surfaceOp: 'append' } : row)
  let session = Session.create(fixture.context.binding.sessionId as never, seed as never)
  const reconstruct = () => { session = Session.fromRestore(session.id, structuredClone(session.events), session.header) }
  const context = (generation = 1) => ({ ...fixture.context,
    binding: { ...fixture.context.binding, generation, ...deterministicIds(fixture.context.binding.runId,
      fixture.context.binding.requestHash, generation) }, events: [...session.events] })
  const marker = makeRetainedRootContextMessage(context() as never, build)
  session.append('user/message', marker, { surfaceOp: 'append' })
  const controls = () => session.deriveMessages().filter(row => row.role === 'user'
    && row.source.kind === 'plugin' && row.source.plugin === 'decision-hub-protected-context')
  const views = (generation: number) => {
    const current = context(generation), old = modelBinding(fixture.context)
    return { dispatch: { ...old.dispatch, generation }, link: { ...old.link, generation }, context: current }
  }
  const verify = (generation: number) => {
    const current = views(generation)
    verifyRetainedRootContext({ sessionId: session.id, messages: session.deriveMessages(),
      provider: current.dispatch.provider, model: current.dispatch.model },
      current.dispatch, current.link, current.context as never)
  }
  return { ...fixture, context, get session() { return session }, marker, controls, views, verify, reconstruct }
}

export async function runPreStep(fixture: Awaited<ReturnType<typeof generationFixture>>, generation: number,
  options: { noTokenMeter?: boolean; onRead?: (reads: number) => void } = {}) {
  const current = fixture.views(generation), binding = current.context.binding
  const prompt = { id: `prompt-generation-${generation}`, role: 'user' as const,
    source: { kind: 'user' as const, rpcId: binding.requestId },
    content: [{ type: 'text' as const, text: `Authenticated generation ${generation} prompt.` }] }
  const correlation = { ...binding, deadlineAt: current.link.deadline_at, terminalAt: null, state: 'running' }
  const agent = { id: fixture.session.id, status: 'running', session: fixture.session }
  let reads = 0
  const bridge: any = Object.create(DecisionHubHostBridge.prototype)
  Object.assign(bridge, {
    config: { runtimeMode: 'live', pluginBuildHash: build, operationTimeoutMs: 60_000,
      sourceCommit: current.link.upstream_identity.source_commit, sourceVersion: current.link.upstream_identity.source_version },
    ctx: { agents: { get: () => agent }, get: () => options.noTokenMeter ? undefined : { estimateMessage: () => 41 } },
    correlations: { getSession: () => correlation, getRun: () => correlation },
    hub: { linkBySession: async () => current.link, prompt: async () => ({ run_id: binding.runId,
      dsh_session_id: binding.sessionId, request_id: binding.requestId, request_hash: binding.requestHash,
      generation, prompt: prompt.content[0]!.text }) },
    cancellations: { requested: () => false }, terminalDrains: { closingForSession: () => false },
    activity: { assertNotFenced: () => {} }, selectedSkillPreStep: async (decision: unknown) => decision,
    readSynthesisReviewContext: async () => {
      reads++
      options.onRead?.(reads)
      return fixture.context(generation)
    },
  })
  const result = await bridge.retainedPreStep({ agent, messages: [], turn: generation, step: 0,
    signal: new AbortController().signal }, async () => ({ kind: 'enter', messages: [prompt] }))
  return { result, reads, prompt }
}

export function appendDecision(fixture: Awaited<ReturnType<typeof generationFixture>>, result: any) {
  fixture.session.append('step/start', { turn: 1, step: 0 })
  for (const message of result.messages) fixture.session.append('user/message', message, { surfaceOp: 'append' })
}
