import { expect, it } from 'vitest';
import { preparePerpetualToolCall, evaluatePerpetualFinalReviewGate } from '../src/final-review-gate.js';
import type { SynthesisReviewContext } from '../src/final-review-gate.js';
import { assertSpecialistsReady } from '../src/host/specialist-sources.js';
import { completeFirsts, completePeers, fixture } from './specialist-fixture.js';
function context(f: ReturnType<typeof fixture>): SynthesisReviewContext {
    return { binding: f.binding, request: f.req, events: f.root, admittedEvidence: [], specialists: { template: f.template } };
}
it('does not let missing selector bindings or first-pass-only data bypass new prepare/finalize obligations', async () => {
    const missing = fixture(), ctx = context(missing);
    expect(() => preparePerpetualToolCall(ctx, {}, 'missing-call')).toThrow('research_provider_native_context_invalid');
    expect(() => evaluatePerpetualFinalReviewGate(ctx, {}, {}, 'missing-call')).toThrow('research_provider_native_context_invalid');
    const first = await completeFirsts(), sources = first.qualify(await first.source());
    const firstContext = { ...context(first), specialists: { template: first.template, sources } };
    expect(() => preparePerpetualToolCall(firstContext, {}, 'missing-call')).toThrow('research_provider_native_context_invalid');
});
it('keeps existing preparation validation after full physical exchange, without granting financial success', async () => {
    const f = await completePeers(), sources = f.qualify(await f.source()), ctx = { ...context(f), specialists: { template: f.template, sources } };
    expect(() => assertSpecialistsReady(sources, f.binding)).not.toThrow();
    let error: unknown;
    try {
        preparePerpetualToolCall(ctx, {}, 'missing-call');
    }
    catch (value) {
        error = value;
    }
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).not.toBe('research_provider_native_context_invalid');
});
it('rejects otherwise qualified sources mixed into a different Run, request, Root or captured generation', async () => {
    const f = await completePeers(), sources = f.qualify(await f.source());
    for (const key of ['runId', 'requestHash', 'sessionId', 'generation'] as const) {
        const changed = { ...f.binding, [key]: key === 'generation' ? 2 : 'wrong' };
        expect(() => assertSpecialistsReady(sources, changed as typeof f.binding)).toThrow('research_provider_native_context_invalid');
    }
});
it('does not treat a pinned quiet snapshot as current completion when another observed child starts', async () => {
    const f = await completePeers(), before = f.qualify(await f.source()), prefixes = before.prefixes;
    const id = 'quantitative-child', events: typeof f.root = [];
    f.children.set(id, events);
    f.descriptors.push({ sessionId: id, parentSessionId: f.binding.sessionId, firstLiveSeq: 2, lifecycleId: 'observed-quantitative' });
    f.add(events, 'session/start', {});
    f.add(events, 'session/end-seed', {});
    f.add(events, 'turn/start', { turn: 0 });
    f.add(events, 'user/message', f.message('quantitative-input', 'only ordinary arithmetic', { kind: 'user' }));
    const current = f.qualify(await f.source(prefixes));
    expect(current.all_started_turns_terminal).toBe(true);
    expect(current.live_all_started_turns_terminal).toBe(false);
    expect(() => assertSpecialistsReady(current, f.binding)).toThrow();
});
