import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { UserMessage } from '@deepseek-ai/dsh-session';
import { completePeers, at } from './specialist-fixture.js';
import { verifySpecialistContext } from '../src/host/specialist-context.js';
import { guardedModelStream } from '../src/host/model-dispatch.js';
import type { HubClient } from '../src/host/hub-client.js';
import type { ModelDispatchOptions } from '../src/host/dsh-public.js';
import { SpecialistExchangeCoordinator } from '../src/host/specialist-exchange.js';
const hooks = vi.hoisted(() => ({ order: [] as string[], prepare: vi.fn(), recorded: vi.fn() }));
vi.mock('../src/host/provider-input.js', async (importOriginal) => {
    const actual = await importOriginal<Record<string, unknown>>();
    return { ...actual, prepareProviderInput: hooks.prepare, recordedProviderStream: hooks.recorded };
});
beforeEach(() => {
    vi.spyOn(Date, 'now').mockReturnValue(at + 100000);
    hooks.order.length = 0;
    hooks.prepare.mockImplementation(async () => { hooks.order.push('receipt'); return { identity: {}, receipt: {} }; });
    hooks.recorded.mockImplementation(async function* (_options, next, _hub, _input, before) { before?.(); yield* next(); });
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('Network disabled in specialist tests'));
});
afterEach(() => { vi.restoreAllMocks(); vi.clearAllMocks(); });
async function setup() {
    const f = await completePeers(), sources = f.qualify(await f.source()), id = 'child-positioning', events = f.children.get(id)!;
    const marker = events.filter(event => event.type === 'user/message' && (event.data.source as {
        plugin?: string;
    }).plugin === 'decision-hub-specialist-context').at(-1)!.data as unknown as UserMessage;
    const session = { id, header: { parentSession: f.binding.sessionId }, events };
    const options: ModelDispatchOptions = { sessionId: id, provider: 'synthetic-route', model: 'synthetic-model', maxTokens: 8192, reasoningEffort: 'medium', messages: [marker], tools: [] };
    const link = { run_id: f.binding.runId, dsh_session_id: f.binding.sessionId, request_hash: f.binding.requestHash, generation: 1, deadline_at: f.req.deadline_at };
    const hub = { linkBySession: vi.fn(async () => link as Awaited<ReturnType<HubClient['linkBySession']>>),
        bindModel: vi.fn<HubClient['bindModel']>().mockImplementation(async () => { hooks.order.push('binding'); }),
        recordProviderInput: vi.fn<HubClient['recordProviderInput']>(), recordProviderToolEmission: vi.fn<HubClient['recordProviderToolEmission']>(),
        recordProviderFinish: vi.fn<HubClient['recordProviderFinish']>() };
    const agents = { get: (agentId: string) => agentId === id ? { id, session } : undefined };
    const scope = async () => ({ host_instance_id: '11111111-1111-1111-1111-111111111111', process_id: 1, started_at: f.req.pit_cutoff_at,
        hub_base_url: 'http://hub.test', workspace_id: 'synthetic-workspace', workspace_cwd_hash: 'd'.repeat(64) });
    let verifier: NonNullable<Parameters<typeof guardedModelStream>[12]> = async (_binding, _link, actual) => {
        hooks.order.push('verify');
        verifySpecialistContext(f.context(sources, id), session, actual);
        return () => { hooks.order.push('delegate-verify'); verifySpecialistContext(f.context(sources, id), session, actual); };
    };
    const next = vi.fn(async function* () { hooks.order.push('delegate'); yield { type: 'finish', reason: { kind: 'stop' } }; });
    const run = async () => {
        const chunks = [];
        for await (const chunk of guardedModelStream(options, next, hub, 'c'.repeat(64), agents, undefined, scope, undefined, undefined, undefined, undefined, undefined, verifier))
            chunks.push(chunk);
        return chunks;
    };
    return { f, options, hub, next, run, setVerifier: (value: typeof verifier) => { verifier = value; }, agent: { id, session } };
}
it('verifies the actual child input before its receipt and Provider delegate', async () => {
    const f = await setup();
    const chunks = await f.run();
    expect(chunks).toEqual([{ type: 'finish', reason: { kind: 'stop' } }]);
    expect(hooks.order).toEqual(['binding', 'verify', 'receipt', 'delegate-verify', 'delegate']);
    expect(f.hub.bindModel.mock.calls[0]![0]).toMatchObject({ max_tokens: 8192, reasoning_effort: 'medium' });
    expect(globalThis.fetch).not.toHaveBeenCalled();
});
it('rechecks the recipient after receipt IO and blocks a newly started own turn before delegation', async () => {
    const k = await setup();
    hooks.prepare.mockImplementation(async () => { hooks.order.push('receipt'); k.f.add(k.f.children.get(k.agent.id)!, 'turn/start', { turn: 2 }); return { identity: {}, receipt: {} }; });
    expect(await k.run()).toMatchObject([{ type: 'finish', reason: { kind: 'error', failure: { code: 'RESEARCH_PROVIDER_NATIVE_CONTEXT_INVALID' } } }]);
    expect(k.next).not.toHaveBeenCalled();
    expect(hooks.order).toEqual(['binding', 'verify', 'receipt', 'delegate-verify']);
});
it('permits the opposite peer to stream and Root to work while this recipient receipt settles', async () => {
    const k = await setup();
    hooks.prepare.mockImplementation(async () => {
        hooks.order.push('receipt');
        k.f.add(k.f.children.get('child-macro_liquidity')!, 'assistant/chunk', { chunk: { type: 'text-delta', text: 'other peer' } });
        k.f.add(k.f.root, 'tool/call', { callId: 'root-own-work', name: 'decision_hub_research', arguments: { requirement_id: 'macro_transmission' } });
        return { identity: {}, receipt: {} };
    });
    expect(await k.run()).toEqual([{ type: 'finish', reason: { kind: 'stop' } }]);
    expect(k.next).toHaveBeenCalledOnce();
});
it('rejects trailing specialist prose in the real Provider hook before receipt/delegate', async () => {
    const k = await setup(), root = { id: k.f.binding.sessionId, session: { id: k.f.binding.sessionId, header: {}, events: k.f.root } };
    const coordinator = new SpecialistExchangeCoordinator({ active: async () => ({ agent: root, binding: k.f.binding, plugin_hash: 'c'.repeat(64) }), current: () => { }, load: async () => k.f.template,
        descriptors: () => k.f.descriptors, freshness: () => k.f.freshness(), controller: k.f.controller, tokenMeter: () => undefined });
    k.setVerifier(async (_binding, link, options) => coordinator.verify(k.agent, options, link));
    k.f.children.get(k.agent.id)![3]!.data.content = [{ type: 'text', text: k.f.selectors.first_pass[1]!.selector + '\nfree brief' }];
    expect(await k.run()).toMatchObject([{ type: 'finish', reason: { kind: 'error', failure: { code: 'RESEARCH_PROVIDER_NATIVE_CONTEXT_INVALID' } } }]);
    expect(hooks.prepare).not.toHaveBeenCalled();
    expect(k.next).not.toHaveBeenCalled();
});
it('blocks a missing body before receipt or any Provider byte is requested', async () => {
    const f = await setup();
    f.options.messages = [];
    const chunks = await f.run();
    expect(chunks).toMatchObject([{ type: 'finish', reason: { kind: 'error', failure: { code: 'RESEARCH_PROVIDER_NATIVE_CONTEXT_INVALID' } } }]);
    expect(hooks.order).toEqual(['binding', 'verify']);
    expect(hooks.prepare).not.toHaveBeenCalled();
    expect(f.next).not.toHaveBeenCalled();
    expect(globalThis.fetch).not.toHaveBeenCalled();
});
