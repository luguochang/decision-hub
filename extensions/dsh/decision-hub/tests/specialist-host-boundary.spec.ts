import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { UserMessage } from '@deepseek-ai/dsh-session';
import { DecisionHubHostBridge, resolveHostConfig } from '../src/host/bridge.js';
import type { ModelAgentLineage, PreStepDecisionPublic } from '../src/host/dsh-public.js';
import { fixture, at } from './specialist-fixture.js';
beforeEach(() => { vi.spyOn(Date, 'now').mockReturnValue(at + 100000); vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('offline')); });
afterEach(() => vi.restoreAllMocks());
function host() {
    const f = fixture(), root: ModelAgentLineage = { id: f.binding.sessionId, session: { id: f.binding.sessionId, header: {}, events: f.root } };
    const child: ModelAgentLineage = { id: 'child-positioning', session: { id: 'child-positioning', header: { parentSession: root.id },
            events: f.children.get('child-positioning')!, deriveMessages: () => [] } };
    const agents = new Map([[root.id, root], [child.id, child]]);
    const correlation = { ...f.binding, state: 'running', deadlineAt: f.req.deadline_at, terminalAt: null };
    const identity = { source_commit: 'd'.repeat(40), source_version: 'synthetic', plugin_build_hash: 'c'.repeat(64) };
    const link = { run_id: f.binding.runId, dsh_session_id: root.id, request_hash: f.binding.requestHash, generation: 1,
        terminal_at: null, deadline_at: f.req.deadline_at, state: 'running', upstream_identity: identity };
    const business = { status: 'researching' };
    const hub = { linkBySession: vi.fn(async () => link), businessStatus: vi.fn(async () => business) };
    const cancellations = { requested: vi.fn(() => false) };
    const read = vi.fn(async () => ({ specialists: { template: f.template } }));
    const bridge = Object.create(DecisionHubHostBridge.prototype) as DecisionHubHostBridge;
    Object.assign(bridge, { ctx: { agents: { get: (id: string) => agents.get(id) }, sessionController: f.controller, get: () => undefined },
        config: resolveHostConfig({ runtimeMode: 'live', sourceCommit: identity.source_commit, sourceVersion: identity.source_version, pluginBuildHash: identity.plugin_build_hash }),
        correlations: { getSession: (id: string) => id === root.id ? correlation : undefined }, cancellations,
        terminalDrains: { closingForSession: () => false }, activity: { assertNotFenced: vi.fn() }, hub,
        nativeCensuses: new Map([[root.id, { correlation, collector: { researchSourceDescriptors: () => f.descriptors, researchSourceRevision: () => 0 } }]]), readSynthesisReviewContext: read });
    const native = bridge as unknown as {
        retainedPreStep(payload: {
            agent: ModelAgentLineage;
            messages: UserMessage[];
            turn: number;
            step: number;
            signal: AbortSignal;
        }, next: () => Promise<PreStepDecisionPublic>): Promise<PreStepDecisionPublic>;
    };
    const step = () => native.retainedPreStep({ agent: child, messages: [], turn: 0, step: 0, signal: new AbortController().signal }, async () => ({ kind: 'enter', messages: [] }));
    return { f, root, child, agents, correlation, link, business, hub, cancellations, read, step };
}
it('uses the real Host pre-step wiring and a fresh authenticated link on every cached use', async () => {
    const h = host(), first = await h.step(), second = await h.step();
    expect(first.kind).toBe('enter');
    expect(second.kind).toBe('enter');
    if (first.kind === 'enter')
        expect(first.messages).toHaveLength(1);
    expect(h.read).toHaveBeenCalledTimes(1);
    expect(h.hub.linkBySession).toHaveBeenCalledTimes(2);
    expect(h.hub.businessStatus).toHaveBeenCalledTimes(2);
    expect(globalThis.fetch).not.toHaveBeenCalled();
});
it('checks current Run status separately when a durable session link is still running', async () => {
    const h = host();
    await h.step();
    h.business.status = 'cancelled';
    await expect(h.step()).rejects.toThrow('research_provider_native_context_invalid');
    expect(h.link.state).toBe('running');
    expect(h.read).toHaveBeenCalledTimes(1);
});
it('rejects current cancellation and terminal authorization despite an authenticated data cache', async () => {
    const h = host();
    await h.step();
    h.cancellations.requested.mockReturnValue(true);
    await expect(h.step()).rejects.toThrow('research_provider_native_context_invalid');
    h.cancellations.requested.mockReturnValue(false);
    h.link.state = 'failed';
    await expect(h.step()).rejects.toThrow('research_provider_native_context_invalid');
    expect(h.read).toHaveBeenCalledTimes(1);
});
it('rejects live plugin identity changes and the original deadline', async () => {
    const h = host();
    await h.step();
    h.link.upstream_identity.plugin_build_hash = 'f'.repeat(64);
    await expect(h.step()).rejects.toThrow('research_provider_native_context_invalid');
    h.link.upstream_identity.plugin_build_hash = 'c'.repeat(64);
    vi.mocked(Date.now).mockReturnValue(Date.parse(h.f.req.deadline_at));
    await expect(h.step()).rejects.toThrow('research_provider_native_context_invalid');
});
it('checks the Root object again after the awaited live link read', async () => {
    const h = host();
    h.hub.linkBySession.mockImplementation(async () => { h.agents.set(h.root.id, { ...h.root }); return h.link; });
    await expect(h.step()).rejects.toThrow('research_provider_native_context_invalid');
    expect(h.read).not.toHaveBeenCalled();
});
it.each(['trailing prose', 'pretty', 'extra', 'wrong role', 'wrong ref'])('rejects malformed specialist intent instead of generic fallback: %s', async (kind) => {
    const h = host(), first = h.f.children.get(h.child.id)![3]!, selector = JSON.parse(h.f.selectors.first_pass[1]!.selector);
    let text = h.f.selectors.first_pass[1]!.selector;
    if (kind === 'trailing prose')
        text += '\nRoot appended free brief';
    if (kind === 'pretty')
        text = JSON.stringify(selector, null, 2);
    if (kind === 'extra')
        text = JSON.stringify({ ...selector, extra: true });
    if (kind === 'wrong role')
        text = JSON.stringify({ ...selector, role: 'arbitrary' });
    if (kind === 'wrong ref')
        text = JSON.stringify({ ...selector, material_ref: { ref: 'other', hash: 'f'.repeat(64) } });
    first.data.content = [{ type: 'text', text }];
    await expect(h.step()).rejects.toThrow('research_provider_native_context_invalid');
});
