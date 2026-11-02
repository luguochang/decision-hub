import { expect, it } from 'vitest';
import { completePeers } from './specialist-fixture.js';
import { readSpecialistSources, assertSpecialistsReady } from '../src/host/specialist-sources.js';
it('independent positive: a stable completed exchange passes original gate', async () => {
    const f = await completePeers();
    const stable = await f.source();
    expect(() => assertSpecialistsReady(f.qualify(stable), f.binding)).not.toThrow();
});
it('independent negative: an already-inspected child starting during later inspect invalidates fresh terminal gate', async () => {
    const f = await completePeers();
    const stable = await f.source();
    expect(() => assertSpecialistsReady(f.qualify(stable), f.binding)).not.toThrow();
    const controller = { inspect: async (id: string) => {
            const observed = structuredClone(await f.controller.inspect(id));
            if (id === 'child-positioning') {
                f.add(f.children.get('child-macro_liquidity')!, 'turn/start', { turn: 2 });
            }
            return observed;
        } };
    const read = await readSpecialistSources({ root_session_id: f.binding.sessionId, run_id: f.req.run_id,
        request_hash: f.binding.requestHash, generation: f.binding.generation, root: f.root,
        policy: f.template.policy, descriptors: f.descriptors, controller, signal: new AbortController().signal });
    const qualified = f.qualify(read);
    expect(f.children.get('child-macro_liquidity')!.at(-1)!.type).toBe('turn/start');
    expect(() => assertSpecialistsReady(qualified, f.binding)).toThrow('research_provider_native_context_invalid');
});
it('uses the captured native guard to reject the same cross-inspect mutation', async () => {
    const f = await completePeers(), freshness = f.freshness();
    const controller = { inspect: async (id: string) => {
            const result = structuredClone(await f.controller.inspect(id));
            if (id === 'child-positioning')
                f.add(f.children.get('child-macro_liquidity')!, 'turn/start', { turn: 2 });
            return result;
        } };
    const value = await readSpecialistSources({ root_session_id: f.binding.sessionId, run_id: f.req.run_id,
        request_hash: f.binding.requestHash, generation: 1, root: f.root, policy: f.template.policy, descriptors: f.descriptors,
        controller, freshness, signal: new AbortController().signal });
    expect(value.live_all_started_turns_terminal).toBe(false);
    expect(() => assertSpecialistsReady(f.qualify(value), f.binding)).toThrow('research_provider_native_context_invalid');
});
it('rechecks the native guard at the later synchronous authorization boundary', async () => {
    const f = await completePeers(), value = f.qualify(await f.source());
    expect(() => assertSpecialistsReady(value, f.binding)).not.toThrow();
    f.add(f.children.get('child-macro_liquidity')!, 'turn/start', { turn: 2 });
    expect(() => assertSpecialistsReady(value, f.binding)).toThrow('research_provider_native_context_invalid');
});
