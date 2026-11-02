import { expect, it } from 'vitest';
import { fixture } from './specialist-fixture.js';
import { SpecialistExchangeCoordinator, type SpecialistServices } from '../src/host/specialist-exchange.js';
import type { ModelAgentLineage, ModelDispatchOptions } from '../src/host/dsh-public.js';
import type { RetainedDispatchLink } from '../src/host/retained-context.js';
function missingObservedBirth() {
    const f = fixture();
    const root: ModelAgentLineage = { id: f.binding.sessionId, session: { id: f.binding.sessionId, header: {}, events: f.root } };
    const child: ModelAgentLineage = { id: 'child-macro_liquidity', session: { id: 'child-macro_liquidity',
            header: { parentSession: f.binding.sessionId }, events: f.children.get('child-macro_liquidity')!, deriveMessages: () => [] } };
    const active = { agent: root, binding: f.binding, plugin_hash: 'c'.repeat(64) };
    const services: SpecialistServices = { active: async () => active, current: () => { }, load: async () => f.template,
        descriptors: () => f.descriptors.filter(row => row.sessionId !== child.id), freshness: () => f.freshness(), controller: f.controller, tokenMeter: () => undefined };
    return { f, child, coordinator: new SpecialistExchangeCoordinator(services) };
}
it('independent negative: active v3 child selector without observed own birth must not fall back to bare prompt', async () => {
    const k = missingObservedBirth();
    await expect(k.coordinator.preStep(k.child, [], new AbortController().signal))
        .rejects.toThrow('research_provider_native_context_invalid');
});
it('independent negative: actual child provider must reject missing bound source instead of skipping its data verifier', async () => {
    const k = missingObservedBirth();
    const options: ModelDispatchOptions = { sessionId: k.child.id, provider: 'synthetic', model: 'synthetic', messages: [] };
    await expect(k.coordinator.verify(k.child, options, {} as RetainedDispatchLink))
        .rejects.toThrow('research_provider_native_context_invalid');
});
