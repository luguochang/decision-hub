import { randomUUID } from 'node:crypto';
import type { ResearchSessionRequest, DecisionReviewOriginalsV1 } from '@decision-hub/contracts-ts';
import type { UserMessage } from '@deepseek-ai/dsh-session';
import type { ModelDispatchOptions, NativeSessionPublic, NativeTokenMeterPublic } from './dsh-public.js';
import { nativeCensusCanonical } from './native-conversation-census.js';
import { specialistInvalid, assertSpecialistMaterialBudget, type SpecialistOriginal } from './specialist-frozen-materials.js';
import { nativeCalls } from './specialist-native.js';
import { materialFor, opposite, specialistBrief, type SpecialistPolicy, type SpecialistStage } from './specialist-policy.js';
import { specialistBindingFor, specialistFirstPassOriginals, specialistNativeEvents, qualifySpecialistDeliveries, assertSpecialistRecipientCurrent, type SpecialistSources } from './specialist-sources.js';
export const specialistContextPlugin = 'decision-hub-specialist-context';
export interface SpecialistContextInput {
    readonly root_session_id: string;
    readonly child_session_id: string;
    readonly generation: number;
    readonly request: ResearchSessionRequest;
    readonly request_hash: string;
    readonly policy: SpecialistPolicy;
    readonly originals: readonly SpecialistOriginal[];
    readonly target_originals: readonly DecisionReviewOriginalsV1['originals'][number][];
    readonly sources: SpecialistSources;
}
function sharedTargets(input: SpecialistContextInput): readonly DecisionReviewOriginalsV1['originals'][number][] {
    const selected = input.target_originals.filter(row => row.source_kind === 'server_material'
        && (row.role === 'candidate_target' || row.role === 'anchor_rule'));
    if (selected.length !== 2)
        return specialistInvalid();
    return selected;
}
export function specialistContextProjection(input: SpecialistContextInput, stageOverride?: SpecialistStage): {
    brief: string;
    body: unknown;
} {
    const originals = input.originals;
    const binding = specialistBindingFor(input.sources, input.child_session_id);
    if (!binding)
        return specialistInvalid();
    const stage = stageOverride ?? (binding.peer_input_id === null ? 'first_pass' : 'peer_review');
    const material: SpecialistOriginal = materialFor(stage === 'first_pass' ? binding.role : opposite(binding.role), originals);
    const targets = sharedTargets(input);
    const firstPass = stage === 'peer_review' ? specialistFirstPassOriginals(input.sources) : [];
    assertSpecialistMaterialBudget({ frozen_originals: [material], target_originals: targets, first_pass_originals: firstPass });
    const requirements = binding.role === 'positioning' && stage === 'first_pass'
        ? input.request.evidence_requirements.filter(row => row.requirement_id === 'derivatives_crowding') : [];
    const body = { schema_version: 'decision-hub-specialist-context.v1', run_id: input.request.run_id,
        request_hash: input.request_hash, generation: stage === 'first_pass' ? binding.creation_generation : binding.peer_generation,
        root_session_id: input.root_session_id,
        child_session_id: input.child_session_id, role: binding.role, stage, lifecycle_id: binding.lifecycle_id,
        creation_call_id: binding.creation_call_id, creation_call_seq: binding.creation_call_seq,
        first_input_id: binding.first_input_id, first_input_sha256: binding.first_input_sha256,
        peer_input_id: stage === 'peer_review' ? binding.peer_input_id : null,
        peer_call_seq: stage === 'peer_review' ? binding.peer_call_seq : null,
        target_originals: targets, frozen_material_original: material,
        first_pass_originals: firstPass,
        evidence_requirements: requirements, pit_cutoff_at: input.request.pit_cutoff_at, deadline_at: input.request.deadline_at,
        execution_budget: input.request.execution_budget, financial_qualified: false, execution_authorized: false,
        proof_scope: 'official_native_specialist_data_delivery', model_understanding_verified: false };
    return { brief: specialistBrief(binding.role, stage), body };
}
function hasNativeDelivery(input: SpecialistContextInput, stage: SpecialistStage): boolean {
    const binding = specialistBindingFor(input.sources, input.child_session_id)!;
    const turn = stage === 'first_pass' ? binding.first_pass : binding.peer_review;
    if (!turn)
        return false;
    const expected = specialistContextProjection(input, stage);
    const events = specialistNativeEvents(input.sources, input.child_session_id)
        .filter(event => event.seq >= turn.started_seq && (turn.end_seq === null || event.seq <= turn.end_seq));
    const messages = events.filter(event => event.type === 'user/message'
        && nativeCensusCanonical(event.data.source) === nativeCensusCanonical({ kind: 'plugin', plugin: specialistContextPlugin })
        && Array.isArray(event.data.content) && nativeCensusCanonical(event.data.content) === nativeCensusCanonical([
        { type: 'text', text: expected.brief }, { type: 'text', text: nativeCensusCanonical(expected.body) }
    ]));
    const firstOutput = events.find(event => ['assistant/message', 'tool/call'].includes(event.type));
    if (messages.length === 0 && !firstOutput)
        return false;
    if (messages.length === 0 || (firstOutput && messages[0]!.seq >= firstOutput.seq))
        return specialistInvalid();
    return true;
}
function assertOwnedAcquisitions(input: Omit<SpecialistContextInput, 'child_session_id'>): void {
    const owns = input.request.evidence_requirements.filter(row => row.requirement_id === 'derivatives_crowding');
    for (const binding of input.sources.bindings) {
        const calls = nativeCalls(specialistNativeEvents(input.sources, binding.session_id).filter(event => event.seq >= binding.first_live_seq));
        for (const call of calls) {
            const acquisition = call.name.endsWith('decision_hub_research') || call.name.endsWith('research_capability_execute');
            if (acquisition && (binding.role !== 'positioning' || owns.length !== 1 || call.args.requirement_id !== owns[0]!.requirement_id))
                return specialistInvalid();
        }
    }
}
/** Qualify original native data delivery independently from turn completion. */
export function qualifySpecialistNativeDeliveries(input: Omit<SpecialistContextInput, 'child_session_id'>): SpecialistSources {
    assertOwnedAcquisitions(input);
    const first = input.sources.bindings.map(binding => ({ role: binding.role, first: hasNativeDelivery({ ...input, child_session_id: binding.session_id }, 'first_pass'), peer: false }));
    const firstSources = qualifySpecialistDeliveries(input.sources, first);
    const bothFirst = firstSources.bindings.length === 2 && firstSources.bindings.every(binding => binding.first_delivery_verified
        && binding.first_pass?.reason === 'completed' && binding.first_pass.settled_seq !== null);
    const all = firstSources.bindings.map(binding => ({ role: binding.role, first: binding.first_delivery_verified,
        peer: bothFirst && binding.peer_input_id !== null ? hasNativeDelivery({ ...input, sources: firstSources, child_session_id: binding.session_id }, 'peer_review') : false }));
    return qualifySpecialistDeliveries(firstSources, all);
}
export function makeSpecialistContextMessage(input: SpecialistContextInput): UserMessage {
    const value = specialistContextProjection(input);
    return { id: randomUUID() as UserMessage['id'], role: 'user', source: { kind: 'plugin', plugin: specialistContextPlugin },
        content: [{ type: 'text', text: value.brief }, { type: 'text', text: nativeCensusCanonical(value.body) }] };
}
function sameMessageData(actual: unknown, expected: UserMessage): boolean {
    if (!actual || typeof actual !== 'object' || Array.isArray(actual))
        return false;
    const row = actual as Record<string, unknown>;
    return row.role === 'user' && nativeCensusCanonical(row.source) === nativeCensusCanonical(expected.source)
        && nativeCensusCanonical(row.content) === nativeCensusCanonical(expected.content);
}
function officialMessage(session: NativeSessionPublic, message: Record<string, unknown>): number {
    const events = session.events?.filter(event => event.type === 'user/message' && (event.data as {
        id?: unknown;
    }).id === message.id);
    if (!events || events.length !== 1 || nativeCensusCanonical(events[0]!.data) !== nativeCensusCanonical(message))
        return specialistInvalid();
    return events[0]!.seq;
}
/** Reuse or replace one official protected child node; no source crosses scopes. */
export function retainSpecialistContext(input: SpecialistContextInput, session: NativeSessionPublic, tokenMeter: NativeTokenMeterPublic | undefined): UserMessage | null {
    const proposed = makeSpecialistContextMessage(input);
    if (session.id !== input.child_session_id || session.header?.parentSession !== input.root_session_id
        || !session.deriveMessages || !session.events)
        return specialistInvalid();
    const markers = session.deriveMessages().filter(message => message.role === 'user' && message.source.kind === 'plugin'
        && message.source.plugin === specialistContextPlugin);
    if (markers.length > 1)
        return specialistInvalid();
    if (!markers.length)
        return proposed;
    const actual = markers[0]!, seq = officialMessage(session, actual as unknown as Record<string, unknown>);
    if (sameMessageData(actual, proposed))
        return null;
    if (!session.append || !tokenMeter)
        return specialistInvalid();
    const count = tokenMeter.estimateMessage(actual);
    if (!Number.isSafeInteger(count) || count < 0)
        return specialistInvalid();
    session.append('compaction/prune', { shadowedRange: { start: seq, end: seq }, shadowedSeqs: [seq], shadowedTokenCount: count });
    session.append('user/message', proposed, { surfaceOp: { op: 'replace', start: seq, end: seq }, sourceEventSeqs: [seq] });
    return null;
}
/** Check final real Provider options before their immutable receipt and delegation. */
export function verifySpecialistContext(input: SpecialistContextInput, session: NativeSessionPublic, options: ModelDispatchOptions): void {
    assertSpecialistRecipientCurrent(input.sources, input.child_session_id);
    const proposed = makeSpecialistContextMessage(input);
    if (options.sessionId !== input.child_session_id || session.id !== input.child_session_id
        || session.header?.parentSession !== input.root_session_id || !Array.isArray(options.messages))
        return specialistInvalid();
    const markers = options.messages.filter(message => message.role === 'user' && message.source.kind === 'plugin'
        && message.source.plugin === specialistContextPlugin);
    if (markers.length !== 1 || !sameMessageData(markers[0], proposed))
        return specialistInvalid();
    officialMessage(session, markers[0] as unknown as Record<string, unknown>);
    if (Buffer.byteLength(nativeCensusCanonical({ messages: options.messages, system: options.system ?? null, tools: options.tools ?? [] }), 'utf8') > 8388608)
        return specialistInvalid();
    options.signal?.throwIfAborted();
}
