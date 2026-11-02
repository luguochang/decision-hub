// Synthetic consumer originals only; no actual specialist-delivery or qualification claim.
import { expect, it } from 'vitest'
import { declaredChildResearchDelivery } from '../src/host/child-research-context.js'
import { childAttributesFixture, event } from './retained-context-child-attributes-support.js'

async function fixture(version = 'v7') {
  const control = await childAttributesFixture([])
  const prefixes = control.context.childResearchSources!.map(source => ({ ...source.prefix,
    providerCalls: source.prefix.providerCalls.map(call => ({ ...call })) }))
  const body = { schema_version: 'decision-hub-protected-context.' + version,
    snapshot_id: 'synthetic-v7-consumer-snapshot', child_research_prefixes: prefixes,
    pending_evidence_delivery: [], specialist_frozen_originals: [], specialist_completed_outputs: [] }
  const message = { id: body.snapshot_id, role: 'user',
    source: { kind: 'plugin', plugin: 'decision-hub-protected-context' },
    content: [{ type: 'text', text: 'Synthetic consumer projection, not a producer receipt.' },
      { type: 'text', text: JSON.stringify(body) }] }
  return { control, body, message, events: [event(2, 'user/message', structuredClone(message))] }
}

function replaceBody(h: Awaited<ReturnType<typeof fixture>>) {
  h.message.content[1]!.text = JSON.stringify(h.body)
  h.events = [event(2, 'user/message', structuredClone(h.message))]
}

it.each(['v5', 'v6', 'v7'])('uses the exact official %s declaration to read only its pinned child prefix', async version => {
  const h = await fixture(version), before = JSON.stringify(h)
  const declared = declaredChildResearchDelivery(h.events, [h.message])
  expect(declared).toBeDefined()
  expect(declared!.prefixes).toHaveLength(1)
  expect(declared!.prefixes[0]).toMatchObject({ sessionId: 'owned-child-attributes', firstLiveSeq: 1, lastSeq: 2 })
  const sources = await h.control.readSources(declared!.prefixes)
  expect(sources).toHaveLength(1)
  expect(sources[0]!.events).toEqual(h.control.childEvents.slice(1))
  expect(JSON.stringify(h)).toBe(before)
})

it.each(['v4', 'v8', 'unknown'])('does not treat unsupported %s as a child delivery declaration', async version => {
  const h = await fixture(version)
  expect(declaredChildResearchDelivery(h.events, [h.message])).toBeUndefined()
})

it.each(['plugin', 'kind'])('does not promote a message with changed source %s', async attack => {
  const h = await fixture()
  if (attack === 'plugin') h.message.source.plugin = 'foreign-plugin'
  else h.message.source.kind = 'user'
  expect(declaredChildResearchDelivery(h.events, [h.message])).toBeUndefined()
})

it.each(['id', 'body', 'duplicate', 'pending-array', 'prefix-array'])(
  'rejects a v7 official declaration with changed %s binding', async attack => {
    const h = await fixture()
    if (attack === 'id') h.message.id = 'copied-id-without-official-original'
    else if (attack === 'body') h.message.content[1]!.text += ' '
    else if (attack === 'duplicate') h.events.push(event(3, 'user/message', structuredClone(h.message)))
    else {
      const body: Record<string, unknown> = structuredClone(h.body)
      body[attack === 'pending-array' ? 'pending_evidence_delivery' : 'child_research_prefixes'] = null
      h.message.content[1]!.text = JSON.stringify(body)
      h.events = [event(2, 'user/message', structuredClone(h.message))]
    }
    expect(() => declaredChildResearchDelivery(h.events, [h.message])).toThrow('research_provider_native_context_invalid')
  })

it.each(['event-hash', 'receipt-hash', 'tail', 'duplicate-prefix'])(
  'rejects %s after v7 declaration when reading the real child originals', async attack => {
    const h = await fixture()
    if (attack === 'event-hash') h.body.child_research_prefixes[0]!.eventsHash = '0'.repeat(64)
    else if (attack === 'receipt-hash') {
      h.body.child_research_prefixes[0]!.providerCalls = [{ callId: 'historical-child-call', receiptHash: '0'.repeat(64) }]
    } else if (attack === 'tail') h.body.child_research_prefixes[0]!.lastSeq++
    else h.body.child_research_prefixes.push(structuredClone(h.body.child_research_prefixes[0]!))
    replaceBody(h)
    const declared = declaredChildResearchDelivery(h.events, [h.message])!
    expect(declared).toBeDefined()
    await expect(h.control.readSources(declared.prefixes)).rejects.toThrow('research_provider_native_context_invalid')
  })
