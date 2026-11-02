import { expect, it } from 'vitest'
import { positioningEventsSchema } from './positioningEvents'
import { eventFull } from './positioningEventFull.fixture'

it('accepts the complete event-context semantics without altering event directional estimates', () => {
  const parsed = positioningEventsSchema.parse(eventFull())
  expect(parsed.events[0].market_context).toHaveProperty('feature_semantics', 'positioning-live-full.v2')
  expect(parsed.events[0].market_context?.crowding.long).toBeNull()
  expect(parsed.events[0].probabilities).toBeNull()
})
it('keeps the old context readable and rejects unknown or half-bound context semantics', () => {
  const old = eventFull(); Reflect.deleteProperty(old.events[0].market_context, 'feature_semantics')
  Reflect.deleteProperty(old.events[0].market_context, 'state')
  expect(positioningEventsSchema.safeParse(old).success).toBe(true)
  const bad = eventFull(); bad.events[0].market_context.feature_semantics = 'binance-research-proxy.v1'
  expect(positioningEventsSchema.safeParse(bad).success).toBe(false)
  const half = eventFull(); Reflect.deleteProperty(half.events[0].market_context, 'state')
  expect(positioningEventsSchema.safeParse(half).success).toBe(false)
})
