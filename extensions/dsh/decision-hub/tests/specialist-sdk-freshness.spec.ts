import { afterEach, expect, it } from 'vitest';
import { Context } from '@deepseek-ai/cordis';
import SessionStore, { SessionId } from '@deepseek-ai/dsh-session';
import AgentRegistry, { type Agent } from '@deepseek-ai/dsh-agent';
import { NativeConversationCensusCollector, type NativeCensusAgent, type NativeCensusEvent } from '../src/host/native-conversation-census.js';
import { DecisionHubHostBridge, resolveHostConfig } from '../src/host/bridge.js';
import type { SpecialistFreshness } from '../src/host/specialist-sources.js';
import { fixture } from './specialist-fixture.js';
const contexts: Context[] = [];
afterEach(async () => {
    for (const ctx of contexts.splice(0))
        await ctx.fiber.dispose();
});
async function sdkFence() {
    const ctx = new Context();
    contexts.push(ctx);
    await ctx.plugin(SessionStore);
    await ctx.plugin(AgentRegistry);
    const f = fixture(), collector = new NativeConversationCensusCollector({ run_id: f.binding.runId, generation: 1,
        root_session_id: f.binding.sessionId, request_hash: f.binding.requestHash, plugin_build_hash: 'c'.repeat(64) }, true);
    ctx.on('agent/created', ({ agent }) => collector.created(agent as unknown as NativeCensusAgent));
    ctx.on('agent/disposed', ({ agent }) => collector.disposed(agent as unknown as NativeCensusAgent));
    ctx.on('session/event', (session, event) => collector.event(session as unknown as NativeCensusAgent['session'], event as unknown as NativeCensusEvent));
    const add = (id: string, parent?: string) => {
        const session = ctx.sessions.create(SessionId(id), { meta: { cwd: 'D:/DH-pos-complete-20261101T155045Z/r8-t5-specialist-candidate/cache/tmp', ...(parent ? { parentSession: SessionId(parent) } : {}) } });
        const agent = { id: session.id, session, status: 'idle', ctx } as unknown as Agent;
        const dispose = ctx.agents.register(agent);
        return { agent, session, dispose };
    };
    const root = add(f.binding.sessionId), macro = add('child-macro_liquidity', root.agent.id), pos = add('child-positioning', root.agent.id);
    const correlation = { ...f.binding, state: 'running', terminalAt: null, deadlineAt: new Date(Date.now() + 600000).toISOString() };
    const bridge = Object.create(DecisionHubHostBridge.prototype) as DecisionHubHostBridge;
    Object.assign(bridge, { ctx, config: resolveHostConfig({}), correlations: { getSession: () => correlation }, cancellations: { requested: () => false },
        terminalDrains: { closingForSession: () => false }, activity: { assertNotFenced: () => { } }, nativeCensuses: new Map([[root.agent.id, { correlation, collector }]]) });
    const active = { agent: root.agent, binding: f.binding, plugin_hash: 'c'.repeat(64) };
    const fresh = () => (bridge as unknown as {
        specialistFreshness(active: unknown, descriptors: unknown): SpecialistFreshness;
    })
        .specialistFreshness(active, collector.researchSourceDescriptors());
    return { ctx, f, collector, root, macro, pos, add, fresh };
}
it('observes real SessionStore append synchronously and keeps the opposite recipient eligible', async () => {
    const s = await sdkFence(), before = s.fresh(), epoch = s.collector.researchSourceRevision();
    s.macro.session.append('turn/start', { turn: 1 });
    expect(s.collector.researchSourceRevision()).toBeGreaterThan(epoch);
    expect(before.completion()).toBe(false);
    expect(() => before.delivery(s.pos.agent.id)).not.toThrow();
    expect(() => before.delivery(s.macro.agent.id)).toThrow();
});
it.each(['first_pass', 'peer_review'])('permits opposite streaming and Root work during concurrent %s delivery', async () => {
    const s = await sdkFence(), before = s.fresh();
    s.macro.session.append('assistant/chunk', { turn: 1, step: 1, chunk: { type: 'text-delta', index: 0, text: 'opposite is working' } });
    s.root.session.append('turn/start', { turn: 1 });
    expect(before.completion()).toBe(false);
    expect(() => before.delivery(s.pos.agent.id)).not.toThrow();
    const after = s.fresh(), epoch = s.collector.researchSourceRevision();
    s.root.session.append('turn/end', { turn: 1, reason: { kind: 'completed' } });
    expect(s.collector.researchSourceRevision()).toBe(epoch);
    expect(after.completion()).toBe(true);
});
it('fences new births and SDK registry disposal without changing unrelated recipient delivery', async () => {
    const s = await sdkFence(), before = s.fresh();
    s.add('new-observed-child', s.root.agent.id);
    expect(before.completion()).toBe(false);
    expect(() => before.delivery(s.pos.agent.id)).not.toThrow();
    const own = s.fresh();
    s.pos.dispose();
    expect(own.completion()).toBe(false);
    expect(() => own.delivery(s.pos.agent.id)).toThrow();
});
it('fails closed on unknown native lifecycle evidence', async () => {
    const s = await sdkFence(), before = s.fresh();
    s.collector.unknown('native_lifecycle_observation_failed');
    expect(before.completion()).toBe(false);
    expect(() => before.delivery(s.pos.agent.id)).toThrow('research_provider_native_context_invalid');
});
