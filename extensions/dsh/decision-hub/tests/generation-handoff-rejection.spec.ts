import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Message } from '@deepseek-ai/dsh-llm'
import type { NativeSessionPublic } from '../src/host/dsh-public.js'
import { fixtureAt } from './retained-context-child-attributes-support.js'
import { providerCanonicalJson } from '../src/host/provider-input.js'
import { makeRetainedRootContextMessage } from '../src/host/retained-context.js'
import { retireClaimedRootContextPredecessor as retire } from '../src/host/retained-context-handoff.js'
import { appendDecision, build, generationFixture, runPreStep } from './generation-handoff-support.js'

beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(fixtureAt))
afterEach(() => vi.restoreAllMocks())
const meter = { estimateMessage: () => 1 }
const invalid = { code: 'research_provider_native_context_invalid' }

it('keeps generation 1 byte-for-byte untouched', async () => {
  const f = await generationFixture(), before = providerCanonicalJson(f.session.events)
  expect(retire(f.context() as never, build, f.session as never, meter)).toBe(false)
  expect(providerCanonicalJson(f.session.events)).toBe(before)
  f.verify(1)
})

it.each(['run_id', 'root_session_id', 'request_hash', 'plugin_build_hash', 'command_request_id', 'generation'])(
  'rejects a native predecessor with foreign %s before any append', async key => {
    const f = await generationFixture(), context = f.context(2)
    const changed = structuredClone(f.marker), body = JSON.parse((changed.content[1] as { text: string }).text)
    body[key] = key === 'generation' ? 3 : 'foreign-identity'
    changed.content[1] = { type: 'text', text: providerCanonicalJson(body) }
    const events = context.events.map(row => row.type === 'user/message' && row.data.id === f.marker.id
      ? { ...row, data: changed } : row)
    const append = vi.fn()
    const session: NativeSessionPublic = { id: f.session.id, header: f.session.header, events: events as never,
      deriveMessages: () => [changed], append }
    expect(() => retire({ ...context, events } as never, build, session, meter)).toThrowError(expect.objectContaining(invalid))
    expect(append).not.toHaveBeenCalled()
  },
)

it('rejects a surface edit that differs from its original native bytes', async () => {
  const f = await generationFixture(), changed = structuredClone(f.marker)
  changed.content[0] = { type: 'text', text: 'Changed original instructions.' }
  const append = vi.fn()
  const session: NativeSessionPublic = { id: f.session.id, header: f.session.header, events: f.session.events,
    deriveMessages: () => [changed], append }
  expect(() => retire(f.context(2) as never, build, session, meter)).toThrowError(expect.objectContaining(invalid))
  expect(append).not.toHaveBeenCalled()
})

it('rejects a changed native prefix rather than trusting an earlier read', async () => {
  const f = await generationFixture(), context = f.context(2)
  const changed = context.events.map(row => row.seq === 0 ? { ...row, time: row.time + 1 } : row)
  expect(() => retire({ ...context, events: changed } as never, build, f.session as never, meter))
    .toThrowError(expect.objectContaining(invalid))
  expect(f.session.events).toHaveLength(context.events.length)
})

it('rejects a skipped generation with no predecessor prompt', async () => {
  const f = await generationFixture(), before = f.session.seq
  await expect(runPreStep(f, 3)).rejects.toMatchObject(invalid)
  expect(f.session.seq).toBe(before)
})

it('rejects stale same-generation RPC replay', async () => {
  const f = await generationFixture()
  appendDecision(f, (await runPreStep(f, 2)).result)
  const before = f.session.seq
  await expect(runPreStep(f, 2)).rejects.toMatchObject(invalid)
  expect(f.session.seq).toBe(before)
})

it('rejects two native controls instead of silently filtering history', async () => {
  const f = await generationFixture()
  f.session.append('user/message', makeRetainedRootContextMessage(f.context() as never, build), { surfaceOp: 'append' })
  const before = f.session.seq
  await expect(runPreStep(f, 2)).rejects.toMatchObject(invalid)
  expect(f.session.seq).toBe(before)
})

it.each([undefined, { estimateMessage: () => -1 }, { estimateMessage: () => .5 }, { estimateMessage: () => Infinity }])(
  'requires the real usable shadow token meter: %j', async tokenMeter => {
    const f = await generationFixture(), before = f.session.seq
    expect(() => retire(f.context(2) as never, build, f.session as never, tokenMeter))
      .toThrowError(expect.objectContaining(invalid))
    expect(f.session.seq).toBe(before)
  },
)

it('authenticates the new complete projection before retiring any control', async () => {
  const f = await generationFixture(), context = f.context(2), before = f.session.seq
  expect(() => retire({ ...context, admittedEvidence: context.admittedEvidence.map(row => ({ ...row,
    excerpt: 'Changed fresh evidence.' })) } as never, build, f.session as never, meter))
    .toThrowError(expect.objectContaining(invalid))
  expect(f.session.seq).toBe(before)
})

it('does not build from a fresh reader that omitted the real handoff prefix', async () => {
  const f = await generationFixture(), old = f.context(2), read = f.context
  f.context = generation => f.session.seq > old.events.length ? old : read(generation)
  await expect(runPreStep(f, 2)).rejects.toMatchObject(invalid)
  expect(f.controls()).toHaveLength(0)
  expect(f.session.events.slice(-2).map(row => row.type)).toEqual(['compaction/prune', 'user/message'])
})

it('does not reuse handoff metadata as authority after Session reconstruction', async () => {
  const f = await generationFixture()
  const { result } = await runPreStep(f, 2)
  appendDecision(f, result)
  f.reconstruct()
  f.verify(2)
  // Every old byte remains in the append log; the verifier still checks the full current body.
  const current = f.controls()[0]!, changed = structuredClone(current)
  changed.content[0] = { type: 'text', text: 'Shortened current control.' }
  const surface = f.session.deriveMessages().map(row => row.id === current.id ? changed : row) as Message[]
  const views = f.views(2)
  const { verifyRetainedRootContext } = await import('../src/host/retained-context.js')
  expect(() => verifyRetainedRootContext({ sessionId: f.session.id, messages: surface,
    provider: views.dispatch.provider, model: views.dispatch.model },
    views.dispatch, views.link, views.context as never)).toThrowError(expect.objectContaining(invalid))
})
