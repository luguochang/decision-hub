import { createHash } from 'node:crypto';
import { researchSessionRequestSchema } from '@decision-hub/contracts-ts';
import { makeSpecialistTemplate } from '../src/host/specialist-exchange.js';
import { specialistNames, specialistSelector, specialistLabel } from '../src/host/specialist-policy.js';
import { readSpecialistFrozenMaterials, specialistInvalid } from '../src/host/specialist-frozen-materials.js';
import { readSpecialistSources } from '../src/host/specialist-sources.js';
import { makeSpecialistContextMessage, qualifySpecialistNativeDeliveries } from '../src/host/specialist-context.js';
import { nativeCensusCanonical } from '../src/host/native-conversation-census.js';
import { deterministicIds } from '../src/host/session-correlation.js';
import type { SessionEventLike } from '../src/host/dsh-public.js';
export const at = Date.parse('2026-11-01T23:00:00Z');
export const stamp = (delta = 0) => new Date(at + delta).toISOString();
export const hash = (value: unknown) => createHash('sha256').update(nativeCensusCanonical(value)).digest('hex');
const required = ['instrument_contract', 'execution_profile', 'comparison_method', 'cost_assumptions', 'cost_policy', 'close_window', 'candidate_target', 'anchor_rule', 'allowed_domain_policy', 'invalidation_policy', 'settings_revision', 'account_snapshot', 'position_context', 'utility_policy', 'policies'];
function original(role: string, optional = false) {
    const parent = { ref: 'original-' + role, hash: 'b'.repeat(64) };
    const body = optional ? { schema_version: 'perpetual-optional-research-original.v1', parent_ref: parent,
        child_path: '/' + role, [role]: { as_of: stamp(), unknown: null, catalog_future_event_time: stamp(86400000) } } : { role };
    return { source_kind: 'server_material', role, source_ref: { ref: 'review-original:server_material:' + role, hash: hash(body) },
        original_ref: optional ? parent : null, body_json: nativeCensusCanonical(body) };
}
export function request() {
    return researchSessionRequestSchema.parse({ schema_version: 'research-session-request.v1',
        request_id: 'research-request:run-specialists', run_id: 'run-specialists', event_id: 'event', trigger_snapshot_id: 'trigger',
        domain_pack_ref: 'crypto', role_profile_ref: 'profile', execution_mode: 'live', research_mode: 'current_decision',
        pit_cutoff_at: stamp(), current_round: 1, evidence_refs: ['synthetic-input'], input_evidence: [{ evidence_id: 'synthetic-input', kind: 'market',
                authority: 'exchange', source_id: 'source', source_url: null, published_at: stamp(-3000), observed_at: stamp(-2000),
                received_at: stamp(-1500), content_hash: 'c'.repeat(64), excerpt: 'Synthetic frozen input.' }], evidence_requirements: [{ requirement_id: 'derivatives_crowding',
                importance: 'hard', description: 'Original derivatives obligation', source_priority: ['source'], authority_floor: 'official',
                preferred_capabilities: ['market.derivatives'], freshness_seconds: 300, minimum_independent_sources: 1, allowed_fallbacks: [], confidence_cap: .5 }],
        target_gaps: [], allowed_capabilities: ['market.derivatives'], execution_budget: { max_evidence_rounds: 2, max_tool_calls: 100, max_subagents: 32,
            total_deadline_seconds: 3600, per_tool_timeout_seconds: 60, per_model_step_timeout_seconds: 600, max_structured_repairs: 1, max_estimated_cost_usd: 100 },
        deadline_at: stamp(3600000), output_schema_ref: 'decision_product_v2.schema.yaml#/$defs/research_decision_synthesis_v2', repair_instructions: null });
}
export function fixture() {
    const req = request(), requestHash = 'a'.repeat(64), ids = deterministicIds(req.run_id, requestHash), binding = { runId: req.run_id, requestHash, generation: 1, ...ids };
    const catalog = { schema_version: 'decision-review-originals.v1', run_id: req.run_id, request_hash: requestHash, as_of: stamp(),
        originals: [...required.map(role => original(role)), original('macro_liquidity_context', true), original('positioning_conditional', true)] };
    const originals = readSpecialistFrozenMaterials(catalog, binding, req.pit_cutoff_at);
    const selectors = { first_pass: specialistNames.map(role => ({ role, selector: specialistSelector(req.run_id, requestHash, role, 'first_pass', originals) })),
        peer_review: specialistNames.map(role => ({ role, selector: specialistSelector(req.run_id, requestHash, role, 'peer_review', originals) })) };
    const prompt = 'MACRO_POSITIONING_DELEGATION=' + nativeCensusCanonical({ schema_version: 'native-macro-positioning-delegation.v3', tool: 'subagent', budget: req.execution_budget, selectors });
    const template = makeSpecialistTemplate(prompt, req, requestHash, catalog as Parameters<typeof makeSpecialistTemplate>[3])!;
    const root: SessionEventLike[] = [], children = new Map<string, SessionEventLike[]>();
    const add = (events: SessionEventLike[], type: string, data: Record<string, unknown>) => { const row = { type, seq: events.length, time: at + events.length, data }; events.push(row); return row; };
    const message = (id: string, text: string, source: Record<string, unknown>) => ({ id, role: 'user', source, content: [{ type: 'text', text }] });
    add(root, 'session/start', {});
    add(root, 'user/message', message('root-first', prompt, { kind: 'user', rpcId: ids.requestId }));
    const descriptors = specialistNames.map(role => ({ sessionId: 'child-' + role, parentSessionId: ids.sessionId, firstLiveSeq: 2, lifecycleId: 'born-' + role }));
    for (const role of specialistNames) {
        const childId = 'child-' + role, events: SessionEventLike[] = [];
        children.set(childId, events);
        add(root, 'tool/call', { callId: 'create-' + role, name: 'subagent', arguments: { description: specialistLabel(role), prompt: selectors.first_pass.find(row => row.role === role)!.selector, run_in_background: true } });
        add(events, 'subagent/descriptor', { version: 3, mode: 'continuable', provider: 'spawn', label: specialistLabel(role) });
        add(events, 'session/end-seed', {});
        add(events, 'turn/start', { turn: 0 });
        add(events, 'user/message', message('input-' + role, selectors.first_pass.find(row => row.role === role)!.selector, { kind: 'user' }));
    }
    const result = (events: SessionEventLike[], callId: string, text: string) => add(events, 'tool/result', { message: { id: 'result-' + callId, role: 'tool', source: { kind: 'tool', callId }, content: [{ type: 'tool-result', toolCallId: callId, isError: false, content: [{ type: 'text', text }] }] } });
    for (const role of specialistNames)
        result(root, 'create-' + role, 'started subagent child-' + role);
    const controller = { inspect: async (id: string) => ({ meta: { id, parentSession: ids.sessionId }, events: children.get(id)! }) };
    const freshness = () => {
        const pinned = new Map([...children].map(([id, events]) => [id, nativeCensusCanonical(events)])), lineage = nativeCensusCanonical(descriptors);
        return { completion: () => lineage === nativeCensusCanonical(descriptors) && pinned.size === children.size
                && [...pinned].every(([id, value]) => nativeCensusCanonical(children.get(id)) === value),
            delivery: (id: string) => {
                if (!pinned.has(id) || nativeCensusCanonical(children.get(id)) !== pinned.get(id))
                    return specialistInvalid();
            } };
    };
    const source = async (declared?: Parameters<typeof readSpecialistSources>[0]['declared']) => readSpecialistSources({ root_session_id: ids.sessionId,
        run_id: req.run_id, request_hash: requestHash, generation: binding.generation,
        root, policy: template.policy, descriptors, controller, freshness: freshness(), signal: new AbortController().signal, ...(declared ? { declared } : {}) });
    const context = (sources: Awaited<ReturnType<typeof source>>, childId: string) => ({ root_session_id: ids.sessionId, child_session_id: childId, generation: binding.generation,
        request: req, request_hash: requestHash, policy: template.policy, originals: template.originals, target_originals: template.target_originals, sources });
    const qualify = (sources: Awaited<ReturnType<typeof source>>) => qualifySpecialistNativeDeliveries(context(sources, ''));
    return { req, binding, catalog, template, prompt, selectors, root, children, descriptors, add, result, message, controller, source, context, qualify, freshness };
}
export async function completeFirsts(f = fixture()) {
    const initial = await f.source();
    for (const role of specialistNames)
        f.add(f.children.get('child-' + role)!, 'user/message', makeSpecialistContextMessage(f.context(initial, 'child-' + role)) as unknown as Record<string, unknown>);
    for (const role of specialistNames) {
        const child = 'child-' + role, events = f.children.get(child)!, output = 'complete original first report ' + role, final = 'complete first final ' + role;
        f.add(events, 'tool/call', { callId: 'report-' + role, name: 'report', arguments: { output } });
        f.result(events, 'report-' + role, 'report accepted by the agent that started you as message report-message-' + role);
        f.add(events, 'assistant/message', { id: 'final-' + role, role: 'assistant', content: [{ type: 'text', text: final }] });
        f.add(events, 'turn/end', { turn: 0, reason: { kind: 'completed' } });
        f.add(f.root, 'user/message', f.message('report-message-' + role, 'Background subagent ' + child + ' reported:\n' + output, { kind: 'subagent-report', form: 'relay', senderSessionId: child }));
        f.add(f.root, 'user/message', f.message('settled-' + role, 'child completed\nIts closing message:\n' + final, { kind: 'subagent-settled', form: 'notice', senderSessionId: child, summary: 'child completed' }));
    }
    return f;
}
export async function completePeers(f?: Awaited<ReturnType<typeof completeFirsts>>) {
    f ??= await completeFirsts();
    for (const role of specialistNames) {
        const child = 'child-' + role, events = f.children.get(child)!, selector = f.selectors.peer_review.find(row => row.role === role)!.selector;
        f.add(f.root, 'tool/call', { callId: 'peer-' + role, name: 'send_message', arguments: { subagent_id: child, message: selector } });
        f.result(f.root, 'peer-' + role, 'message queued as the next turn for subagent ' + child);
        f.add(events, 'turn/start', { turn: 1 });
        f.add(events, 'user/message', f.message('peer-input-' + role, selector, { kind: 'coordinator', form: 'relay', senderSessionId: f.binding.sessionId }));
    }
    const sources = f.qualify(await f.source());
    for (const role of specialistNames) {
        const child = 'child-' + role, events = f.children.get(child)!, output = 'complete peer original ' + role, final = 'peer final ' + role;
        f.add(events, 'user/message', makeSpecialistContextMessage(f.context(sources, child)) as unknown as Record<string, unknown>);
        f.add(events, 'tool/call', { callId: 'peer-report-' + role, name: 'report', arguments: { output } });
        f.result(events, 'peer-report-' + role, 'report accepted by the agent that started you as message peer-report-message-' + role);
        f.add(events, 'assistant/message', { id: 'peer-final-' + role, role: 'assistant', content: [{ type: 'text', text: final }] });
        f.add(events, 'turn/end', { turn: 1, reason: { kind: 'completed' } });
        f.add(f.root, 'user/message', f.message('peer-report-message-' + role, 'Background subagent ' + child + ' reported:\n' + output, { kind: 'subagent-report', form: 'relay', senderSessionId: child }));
        f.add(f.root, 'user/message', f.message('peer-settled-' + role, 'child completed\nIts closing message:\n' + final, { kind: 'subagent-settled', form: 'notice', senderSessionId: child, summary: 'child completed' }));
    }
    return f;
}
