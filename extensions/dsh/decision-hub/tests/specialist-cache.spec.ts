import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { Message } from '@deepseek-ai/dsh-llm';
import type { ModelAgentLineage } from '../src/host/dsh-public.js';
import { SpecialistExchangeCoordinator, type SpecialistServices, type SpecialistTemplate } from '../src/host/specialist-exchange.js';
import { at, fixture } from './specialist-fixture.js';
beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(at + 100000));
afterEach(() => vi.restoreAllMocks());
function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (error: unknown) => void;
    const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
    return { promise, resolve, reject };
}
function kit() {
    const f = fixture(), root: ModelAgentLineage = { id: f.binding.sessionId, session: { id: f.binding.sessionId, header: {}, events: f.root } };
    const state = { allowed: true, root }, child = (role: string): ModelAgentLineage => ({ id: 'child-' + role, session: { id: 'child-' + role,
            header: { parentSession: f.binding.sessionId }, events: f.children.get('child-' + role)!, deriveMessages: () => f.children.get('child-' + role)!
                .filter(event => event.type === 'user/message').map(event => event.data) as unknown as Message[] } });
    const active = (agent = state.root) => ({ agent, binding: f.binding, plugin_hash: 'c'.repeat(64) });
    const services: SpecialistServices = { active: vi.fn(async () => {
            if (!state.allowed)
                throw new Error('permission revoked');
            return active();
        }),
        current: scope => {
            if (!state.allowed || scope.agent !== state.root)
                throw new Error('stale root or permission');
        },
        load: vi.fn(async () => f.template), descriptors: () => f.descriptors, freshness: () => f.freshness(), controller: f.controller, tokenMeter: () => undefined };
    return { f, state, child, active, services, coordinator: new SpecialistExchangeCoordinator(services) };
}
it('caches only the immutable template while authenticating every child use freshly', async () => {
    const k = kit(), signal = new AbortController().signal;
    const first = await k.coordinator.preStep(k.child('macro_liquidity'), [], signal);
    const second = await k.coordinator.preStep(k.child('positioning'), [], signal);
    expect(first).not.toBeNull();
    expect(second).not.toBeNull();
    expect(k.services.load).toHaveBeenCalledTimes(1);
    expect(k.services.active).toHaveBeenCalledTimes(2);
    k.state.allowed = false;
    await expect(k.coordinator.preStep(k.child('macro_liquidity'), [], signal)).rejects.toThrow('permission revoked');
    expect(k.services.load).toHaveBeenCalledTimes(1);
});
it('shares concurrent initial fill without changing the pinned template', async () => {
    const k = kit(), fill = deferred<SpecialistTemplate | undefined>();
    k.services.load = vi.fn(() => fill.promise);
    const signal = new AbortController().signal;
    const first = k.coordinator.preStep(k.child('macro_liquidity'), [], signal), second = k.coordinator.preStep(k.child('positioning'), [], signal);
    await Promise.resolve();
    await Promise.resolve();
    expect(k.services.load).toHaveBeenCalledTimes(1);
    fill.resolve(k.f.template);
    expect((await Promise.all([first, second])).every(message => message !== null)).toBe(true);
});
it('does not publish a cancelled initial fill into the cache', async () => {
    const k = kit(), fill = deferred<SpecialistTemplate | undefined>(), owner = new AbortController();
    k.services.load = vi.fn(() => fill.promise);
    const pending = k.coordinator.preStep(k.child('macro_liquidity'), [], owner.signal);
    const rejected = expect(pending).rejects.toThrow();
    await Promise.resolve();
    owner.abort(new Error('cancelled caller'));
    fill.resolve(k.f.template);
    await rejected;
    k.services.load = vi.fn(async () => k.f.template);
    expect(await k.coordinator.preStep(k.child('positioning'), [], new AbortController().signal)).not.toBeNull();
    expect(k.services.load).toHaveBeenCalledTimes(1);
});
it('re-authenticates data after child disposal and never takes memory as cold-resume proof', async () => {
    const k = kit(), signal = new AbortController().signal;
    await k.coordinator.preStep(k.child('macro_liquidity'), [], signal);
    k.coordinator.forget('child-macro_liquidity');
    await k.coordinator.preStep(k.child('macro_liquidity'), [], signal);
    expect(k.services.load).toHaveBeenCalledTimes(2);
});
it('rejects a stale root object completing a fill after disposal', async () => {
    const k = kit(), fill = deferred<SpecialistTemplate | undefined>();
    k.services.load = vi.fn(() => fill.promise);
    const pending = k.coordinator.preStep(k.child('macro_liquidity'), [], new AbortController().signal);
    const rejected = expect(pending).rejects.toThrow();
    await Promise.resolve();
    k.coordinator.forget(k.f.binding.sessionId);
    fill.resolve(k.f.template);
    await rejected;
});
it('rejects changed original data instead of silently refreshing an existing template', () => {
    const k = kit(), other = fixture();
    k.coordinator.remember(k.active(), k.f.template);
    const forged = structuredClone(other.template);
    expect(() => k.coordinator.remember(k.active(), forged)).toThrow();
});
it('rejects a child disposed during native inspection even if the Root registry object remains', async () => {
    const k = kit(), inspection = deferred<Awaited<ReturnType<typeof k.services.controller.inspect>>>(), entered = deferred<void>();
    const original = k.services.controller.inspect;
    k.services.controller.inspect = vi.fn(async (id, signal) => {
        if (id === 'child-macro_liquidity') {
            entered.resolve();
            return inspection.promise;
        }
        return original(id, signal);
    });
    const pending = k.coordinator.preStep(k.child('macro_liquidity'), [], new AbortController().signal);
    const rejected = expect(pending).rejects.toThrow();
    await entered.promise;
    k.coordinator.forget('child-macro_liquidity');
    inspection.resolve(await original('child-macro_liquidity', new AbortController().signal));
    await rejected;
});
it('leaves ordinary quantitative and reviewer children on their existing generic path', async () => {
    const k = kit(), generic: ModelAgentLineage = { id: 'ordinary', session: { id: 'ordinary', header: { parentSession: k.f.binding.sessionId },
            events: [{ type: 'user/message', seq: 0, time: at, data: { id: 'generic-input', role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: 'ordinary bounded arithmetic' }] } }] } };
    expect(await k.coordinator.preStep(generic, [], new AbortController().signal)).toBeNull();
    expect(k.services.active).not.toHaveBeenCalled();
    expect(k.services.load).not.toHaveBeenCalled();
});
