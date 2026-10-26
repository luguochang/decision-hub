import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { providerCanonicalJson } from '../src/host/provider-input.js'
import { fixtureAt } from './retained-context-child-attributes-support.js'
import { makeClaimedRootContextMessage } from '../src/host/retained-context.js'
import { build } from './generation-handoff-support.js'
import type { NativeSessionPublic, NativeSessionEventPublic } from '../src/host/dsh-public.js'
import { appendDecision, generationFixture, runPreStep } from './generation-handoff-support.js'

beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(fixtureAt))
afterEach(() => vi.restoreAllMocks())

it('hands the official surface to generation 2 while retaining every original native event', async () => {
  const fixture = await generationFixture()
  fixture.verify(1)
  const before = providerCanonicalJson(fixture.session.events)
  const old = fixture.session.events.at(-1)!
  const { result, reads } = await runPreStep(fixture, 2)
  appendDecision(fixture, result)
  expect(() => fixture.verify(2)).not.toThrow()
  expect(fixture.controls()).toHaveLength(1)
  expect(providerCanonicalJson(fixture.session.events.slice(0, old.seq + 1))).toBe(before)
  const handoff = fixture.session.events.find(row => row.type === 'user/message'
    && row.data.source?.kind === 'plugin' && row.data.source.plugin === 'decision-hub-context-handoff')!
  if (handoff.type !== 'user/message') throw new Error('fixture handoff missing')
  expect(handoff.surfaceOp).toEqual({ op: 'replace', start: old.seq, end: old.seq })
  expect(handoff.sourceEventSeqs).toEqual([old.seq])
  const current = fixture.controls()[0]!
  const body = JSON.parse((current.content[1] as { text: string }).text)
  expect(body.native_last_seq).toBe(handoff.seq)
  expect(body.native_last_seq).toBeLessThan(fixture.session.events.find(row => row.type === 'step/start')!.seq)
  expect(fixture.session.events[old.seq + 1]!.type).toBe('compaction/prune')
  const pruneData = (fixture.session.events[old.seq + 1]! as NativeSessionEventPublic).data
  expect((pruneData as Record<string, unknown>).shadowedTokenCount).toBe(41)
  expect(reads).toBe(2)
})

it('supports generation 3 without reviving an older control or erasing its proof', async () => {
  const fixture = await generationFixture()
  appendDecision(fixture, (await runPreStep(fixture, 2)).result)
  fixture.verify(2)
  fixture.reconstruct()
  fixture.verify(2)
  appendDecision(fixture, (await runPreStep(fixture, 3)).result)
  expect(() => fixture.verify(3)).not.toThrow()
  expect(fixture.controls()).toHaveLength(1)
  const notices = fixture.session.deriveMessages().filter(row => row.role === 'user'
    && row.source.kind === 'plugin' && row.source.plugin === 'decision-hub-context-handoff')
  expect(notices).toHaveLength(2)
})

function compact(fixture: Awaited<ReturnType<typeof generationFixture>>) {
  const original = fixture.session.events.at(-1)!
  const session: NativeSessionPublic = fixture.session
  session.append!('compaction/prune', { shadowedRange: { start: original.seq, end: original.seq },
    shadowedSeqs: [original.seq], shadowedTokenCount: 41 })
  fixture.session.append('user/message', { id: 'synthetic-compaction-summary' as never, role: 'user',
    source: { kind: 'plugin', plugin: 'synthetic-compactor' },
    content: [{ type: 'text', text: 'Synthetic historical summary; complete original remains in native events.' }] },
  { surfaceOp: { op: 'replace', start: original.seq, end: original.seq }, sourceEventSeqs: [original.seq] })
}

it('the original projection and verifier accept an already compacted predecessor', async () => {
  const fixture = await generationFixture()
  compact(fixture)
  const current = fixture.context(2), message = makeClaimedRootContextMessage(current as never, build)
  appendDecision(fixture, { messages: [{ id: 'next-prompt', role: 'user',
    source: { kind: 'user', rpcId: current.binding.requestId }, content: [{ type: 'text', text: 'Original next prompt.' }] }, message] })
  expect(() => fixture.verify(2)).not.toThrow()
})

it('does not require a token meter or retire anything when no control remains on the official surface', async () => {
  const fixture = await generationFixture()
  compact(fixture)
  const before = providerCanonicalJson(fixture.session.events)
  const { result } = await runPreStep(fixture, 2, { noTokenMeter: true })
  expect(providerCanonicalJson(fixture.session.events)).toBe(before)
  appendDecision(fixture, result)
  expect(() => fixture.verify(2)).not.toThrow()
  expect(fixture.controls()).toHaveLength(1)
})
