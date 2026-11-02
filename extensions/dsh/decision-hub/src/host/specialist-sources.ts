import { foldSubagentDescriptor } from '@deepseek-ai/dsh-subagent';
import { deterministicIds } from './session-correlation.js';
import type { SessionEventLike, SessionControllerPublic } from './dsh-public.js';
import { nativeCensusCanonical, type NativeResearchSourceDescriptor } from './native-conversation-census.js';
import { specialistInvalid, specialistTextHash, specialistHash } from './specialist-frozen-materials.js';
import { parseSpecialistSelector, specialistLabel, type SpecialistName, type SpecialistPolicy } from './specialist-policy.js';
import { assertNativeToolScope, checkedNativeEvents, messageText, nativeCalls, nativeRecord, readNativeTurn, successfulResultText, verifyChildCreationResult, type NativeCall, type NativeTurn } from './specialist-native.js';
export interface SpecialistBinding {
    readonly role: SpecialistName;
    readonly session_id: string;
    readonly lifecycle_id: string;
    readonly first_live_seq: number;
    readonly creation_call_id: string;
    readonly creation_call_seq: number;
    readonly creation_generation: number;
    readonly creation_result_verified: boolean;
    readonly first_input_id: string;
    readonly first_input_sha256: string;
    readonly first_pass: NativeTurn | null;
    readonly peer_call_seq: number | null;
    readonly peer_generation: number | null;
    readonly peer_input_id: string | null;
    readonly peer_review: NativeTurn | null;
    readonly first_delivery_verified: boolean;
    readonly peer_delivery_verified: boolean;
}
export interface SpecialistSources {
    readonly identity: {
        readonly runId: string;
        readonly requestHash: string;
        readonly sessionId: string;
        readonly generation: number;
    };
    readonly bindings: readonly SpecialistBinding[];
    readonly prefixes: readonly SpecialistNativePrefix[];
    readonly all_started_turns_terminal: boolean;
    readonly live_all_started_turns_terminal: boolean;
}
export interface SpecialistNativePrefix extends NativeResearchSourceDescriptor {
    readonly lastSeq: number;
    readonly eventsHash: string;
}
export function declaredSpecialistPrefixes(root: readonly SessionEventLike[], messages: readonly unknown[], binding: {
    runId: string;
    requestHash: string;
    sessionId: string;
    generation: number;
}): readonly SpecialistNativePrefix[] | undefined {
    const markers = messages.map(value => nativeRecord(value)).filter(row => row.role === 'user'
        && nativeRecord(row.source).kind === 'plugin' && nativeRecord(row.source).plugin === 'decision-hub-protected-context');
    const message = markers.at(-1);
    if (!message)
        return undefined;
    const blocks = message.content;
    if (!Array.isArray(blocks) || blocks.length !== 2 || typeof nativeRecord(blocks[1]).text !== 'string')
        return specialistInvalid();
    const body = nativeRecord(JSON.parse(nativeRecord(blocks[1]).text as string));
    if (body.schema_version !== 'decision-hub-protected-context.v7')
        return undefined;
    const actual = root.filter(event => event.type === 'user/message' && event.data.id === message.id);
    if (markers.length !== 1 || actual.length !== 1 || nativeCensusCanonical(actual[0]!.data) !== nativeCensusCanonical(message)
        || body.snapshot_id !== message.id || body.run_id !== binding.runId || body.request_hash !== binding.requestHash
        || body.root_session_id !== binding.sessionId || body.generation !== binding.generation
        || !Array.isArray(body.specialist_native_prefixes) || body.specialist_native_prefixes.length > 63)
        return specialistInvalid();
    return body.specialist_native_prefixes as unknown as readonly SpecialistNativePrefix[];
}
type Source = {
    descriptor: NativeResearchSourceDescriptor;
    events: readonly SessionEventLike[];
};
type Pending = {
    readonly child_id: string;
    readonly messages: readonly Record<string, unknown>[];
};
const authentic = new WeakSet<object>();
export interface SpecialistFreshness {
    completion(): boolean;
    delivery(childId: string): void;
}
const currentBySources = new WeakMap<object, SpecialistFreshness>();
const nativeBySources = new WeakMap<object, readonly Source[]>();
function freeze<T>(value: T): T {
    if (value !== null && typeof value === 'object') {
        Object.values(value).forEach(freeze);
        Object.freeze(value);
    }
    return value;
}
function sourceOf(message: Record<string, unknown>): Record<string, unknown> { return nativeRecord(message.source); }
function firstMessage(source: Source, pending?: Pending): {
    message: Record<string, unknown>;
    seq: number | null;
} | null {
    const real = source.events.filter(event => event.seq >= source.descriptor.firstLiveSeq && event.type === 'user/message'
        && sourceOf(event.data).kind === 'user');
    if (real.length > 1)
        return specialistInvalid();
    if (real.length)
        return { message: real[0]!.data, seq: real[0]!.seq };
    const proposed = pending?.child_id === source.descriptor.sessionId
        ? pending.messages.filter(message => sourceOf(message).kind === 'user') : [];
    if (proposed.length > 1)
        return specialistInvalid();
    return proposed.length ? { message: proposed[0]!, seq: null } : null;
}
function creationCall(root: readonly SessionEventLike[], text: string, role: SpecialistName): NativeCall {
    const candidates = nativeCalls(root).filter(call => call.name === 'subagent' && call.args.prompt === text);
    if (candidates.length !== 1)
        return specialistInvalid();
    const call = candidates[0]!;
    if (call.args.description !== specialistLabel(role) || call.args.run_in_background === false
        || Object.keys(call.args).some(key => !['prompt', 'description', 'run_in_background'].includes(key)))
        return specialistInvalid();
    return call;
}
function initialTurn(source: Source, root: readonly SessionEventLike[], inputSeq: number | null, call: NativeCall): NativeTurn | null {
    if (inputSeq === null)
        return null;
    const first = source.events.find(event => event.seq >= source.descriptor.firstLiveSeq && event.type === 'turn/start');
    if (!first)
        return specialistInvalid();
    const turn = readNativeTurn(source.events, root, source.descriptor.sessionId, inputSeq, call.event.seq);
    if (turn.started_seq !== first.seq)
        return specialistInvalid();
    const until = turn.end_seq ?? source.events.at(-1)?.seq ?? -1;
    assertNativeToolScope(source.events.filter(event => event.seq >= turn.started_seq && event.seq <= until), false, false);
    return turn;
}
function sourceGeneration(root: readonly SessionEventLike[], call: NativeCall, runId: string, requestHash: string, currentGeneration: number): number {
    const matches: number[] = [];
    for (let generation = 1; generation <= currentGeneration; generation++) {
        const id = deterministicIds(runId, requestHash, generation).requestId;
        const prompts = root.filter(event => event.type === 'user/message' && event.seq < call.event.seq
            && nativeRecord(event.data.source).kind === 'user' && nativeRecord(event.data.source).rpcId === id);
        if (prompts.length > 1)
            return specialistInvalid();
        if (prompts.length)
            matches.push(generation);
    }
    if (!matches.length)
        return specialistInvalid();
    return matches.at(-1)!;
}
function bindSource(source: Source, root: readonly SessionEventLike[], policy: SpecialistPolicy, generation: number, pending?: Pending): SpecialistBinding | null {
    const first = firstMessage(source, pending);
    if (!first)
        return null;
    const selector = parseSpecialistSelector(messageText(first.message), policy);
    if (!selector)
        return null;
    const descriptor = foldSubagentDescriptor(source.events as Parameters<typeof foldSubagentDescriptor>[0]);
    if (selector.stage !== 'first_pass' || nativeCensusCanonical(sourceOf(first.message)) !== '{"kind":"user"}'
        || typeof first.message.id !== 'string' || !first.message.id || descriptor?.mode !== 'continuable'
        || descriptor.provider !== 'spawn' || descriptor.label !== specialistLabel(selector.role))
        return specialistInvalid();
    const call = creationCall(root, messageText(first.message), selector.role);
    const turn = initialTurn(source, root, first.seq, call);
    if (turn) {
        const until = turn.end_seq ?? source.events.at(-1)?.seq ?? -1;
        assertNativeToolScope(source.events.filter(event => event.seq >= turn.started_seq && event.seq <= until), selector.role === 'macro_liquidity', false);
    }
    return { role: selector.role, session_id: source.descriptor.sessionId, lifecycle_id: source.descriptor.lifecycleId,
        first_live_seq: source.descriptor.firstLiveSeq, creation_call_id: call.id, creation_call_seq: call.event.seq,
        creation_generation: sourceGeneration(root, call, selector.run_id, selector.request_hash, generation),
        creation_result_verified: verifyChildCreationResult(root, call, source.descriptor.sessionId),
        first_input_id: String(first.message.id), first_input_sha256: specialistTextHash(messageText(first.message)),
        first_pass: turn, peer_call_seq: null, peer_generation: null, peer_input_id: null, peer_review: null,
        first_delivery_verified: false, peer_delivery_verified: false };
}
function terminal(turn: NativeTurn | null): turn is NativeTurn {
    return turn !== null && turn.end_seq !== null && turn.reason === 'completed' && turn.settled_seq !== null && turn.outputs.length > 0;
}
function peerBinding(binding: SpecialistBinding, source: Source, root: readonly SessionEventLike[], bindings: readonly SpecialistBinding[], policy: SpecialistPolicy, generation: number, pending?: Pending): SpecialistBinding {
    const peers = source.events.filter(event => event.seq >= binding.first_live_seq && event.type === 'user/message'
        && sourceOf(event.data).kind === 'coordinator').map(event => ({ message: event.data, seq: event.seq }));
    const proposed = pending?.child_id === binding.session_id ? pending.messages.filter(message => sourceOf(message).kind === 'coordinator') : [];
    const all = [...peers, ...proposed.map(message => ({ message, seq: null }))];
    if (all.length > 1)
        return specialistInvalid();
    if (!all.length)
        return binding;
    const input = all[0]!, selector = parseSpecialistSelector(messageText(input.message), policy);
    const sender = sourceOf(input.message);
    if (!selector || selector.role !== binding.role || selector.stage !== 'peer_review'
        || sender.kind !== 'coordinator' || sender.form !== 'relay' || sender.senderSessionId !== source.descriptor.parentSessionId)
        return specialistInvalid();
    const calls = nativeCalls(root).filter(call => call.name === 'send_message' && call.args.subagent_id === binding.session_id
        && call.args.message === messageText(input.message));
    if (calls.length !== 1 || Object.keys(calls[0]!.args).sort().join(',') !== 'message,subagent_id'
        || bindings.length !== 2 || bindings.some(value => !terminal(value.first_pass)
        || value.first_pass!.settled_seq! >= calls[0]!.event.seq))
        return specialistInvalid();
    const result = successfulResultText(root, calls[0]!.id);
    if (result !== null && result !== 'message queued as the next turn for subagent ' + binding.session_id)
        return specialistInvalid();
    const turn = input.seq === null ? null : readNativeTurn(source.events, root, binding.session_id, input.seq, calls[0]!.event.seq);
    if (turn) {
        const until = turn.end_seq ?? source.events.at(-1)?.seq ?? -1;
        assertNativeToolScope(source.events.filter(event => event.seq >= turn.started_seq && event.seq <= until), binding.role === 'macro_liquidity', true);
    }
    return { ...binding, peer_call_seq: calls[0]!.event.seq,
        peer_generation: sourceGeneration(root, calls[0]!, selector.run_id, selector.request_hash, generation),
        peer_input_id: String(input.message.id), peer_review: turn };
}
function allTurnsTerminal(sources: readonly Source[]): boolean {
    return sources.every(source => source.events.filter(event => event.seq >= source.descriptor.firstLiveSeq && event.type === 'turn/start')
        .every(start => source.events.some(end => end.seq > start.seq && end.type === 'turn/end' && end.data.turn === start.data.turn)));
}
export interface SpecialistSourceRead {
    root_session_id: string;
    run_id: string;
    request_hash: string;
    generation: number;
    root: readonly SessionEventLike[];
    policy: SpecialistPolicy;
    descriptors: readonly NativeResearchSourceDescriptor[];
    controller: Pick<SessionControllerPublic, 'inspect'>;
    signal: AbortSignal;
    pending?: Pending;
    declared?: readonly SpecialistNativePrefix[];
    freshness?: SpecialistFreshness;
}
function validateObservedLineages(input: SpecialistSourceRead): void {
    if (input.descriptors.length > 63 || new Set(input.descriptors.map(value => value.sessionId)).size !== input.descriptors.length)
        return specialistInvalid();
    for (const descriptor of input.descriptors) {
        const seen = new Set<string>([descriptor.sessionId]);
        let parent = descriptor.parentSessionId;
        while (parent !== input.root_session_id) {
            if (seen.has(parent))
                return specialistInvalid();
            seen.add(parent);
            const row = input.descriptors.find(value => value.sessionId === parent);
            if (!row)
                return specialistInvalid();
            parent = row.parentSessionId;
        }
    }
}
/** Inspect only collector-observed native lineages; no UUID search or fresh research. */
export async function readSpecialistSources(input: SpecialistSourceRead): Promise<SpecialistSources> {
    const selectors = [...input.policy.first_pass, ...input.policy.peer_review].map(row => parseSpecialistSelector(row.selector, input.policy));
    if (selectors.length !== 4 || selectors.some(row => !row || row.run_id !== input.run_id || row.request_hash !== input.request_hash))
        return specialistInvalid();
    const sources: Source[] = [];
    const liveSources: Source[] = [];
    validateObservedLineages(input);
    for (const descriptor of input.descriptors) {
        input.signal.throwIfAborted();
        const raw = await input.controller.inspect(descriptor.sessionId, input.signal);
        input.signal.throwIfAborted();
        if (raw.meta.id !== descriptor.sessionId || raw.meta.parentSession !== descriptor.parentSessionId
            || !descriptor.lifecycleId || !Number.isSafeInteger(descriptor.firstLiveSeq) || descriptor.firstLiveSeq < 0)
            return specialistInvalid();
        const live = { descriptor, events: checkedNativeEvents(raw.events) };
        liveSources.push(live);
        const declared = input.declared?.filter(value => value.sessionId === descriptor.sessionId);
        if (input.declared && declared?.length === 0)
            continue;
        if (declared && declared.length !== 1)
            return specialistInvalid();
        const pin = declared?.[0];
        const events = pin ? live.events.slice(0, pin.lastSeq + 1) : live.events;
        if (pin && (pin.parentSessionId !== descriptor.parentSessionId || pin.firstLiveSeq !== descriptor.firstLiveSeq
            || pin.lifecycleId !== descriptor.lifecycleId || !Number.isSafeInteger(pin.lastSeq)
            || pin.lastSeq < descriptor.firstLiveSeq - 1 || pin.lastSeq >= live.events.length
            || specialistHash(events) !== pin.eventsHash))
            return specialistInvalid();
        sources.push({ descriptor, events });
    }
    if (input.declared && (new Set(input.declared.map(value => value.sessionId)).size !== input.declared.length
        || sources.length !== input.declared.length))
        return specialistInvalid();
    const direct = sources.filter(source => source.descriptor.parentSessionId === input.root_session_id);
    const bound = direct.map(source => bindSource(source, input.root, input.policy, input.generation, input.pending)).filter((value): value is SpecialistBinding => value !== null);
    if (bound.length > 2 || new Set(bound.map(value => value.role)).size !== bound.length)
        return specialistInvalid();
    const bindings = bound.map(binding => peerBinding(binding, direct.find(source => source.descriptor.sessionId === binding.session_id)!, input.root, bound, input.policy, input.generation, input.pending)).sort((a, b) => a.role.localeCompare(b.role));
    const prefixes = sources.map(source => ({ ...source.descriptor, lastSeq: source.events.at(-1)?.seq ?? -1,
        eventsHash: specialistHash(source.events) }));
    const value = freeze({ bindings, prefixes, identity: { runId: input.run_id, requestHash: input.request_hash,
            sessionId: input.root_session_id, generation: input.generation }, all_started_turns_terminal: allTurnsTerminal(sources),
        live_all_started_turns_terminal: allTurnsTerminal(liveSources) && input.freshness?.completion() === true });
    authentic.add(value);
    if (input.freshness)
        currentBySources.set(value, input.freshness);
    nativeBySources.set(value, sources);
    return value;
}
export function specialistBindingFor(value: SpecialistSources, childId: string): SpecialistBinding | undefined {
    if (!authentic.has(value))
        return specialistInvalid();
    return value.bindings.find(binding => binding.session_id === childId);
}
export function specialistNativeEvents(value: SpecialistSources, childId: string): readonly SessionEventLike[] {
    if (!authentic.has(value))
        return specialistInvalid();
    const source = nativeBySources.get(value)?.find(item => item.descriptor.sessionId === childId);
    if (!source)
        return specialistInvalid();
    return source.events;
}
export function specialistCompletedOutputs(value: SpecialistSources): readonly unknown[] {
    if (!authentic.has(value))
        return specialistInvalid();
    return value.bindings.flatMap(binding => (['first_pass', 'peer_review'] as const).flatMap(stage => {
        const turn = binding[stage];
        const delivered = stage === 'first_pass' ? binding.first_delivery_verified : binding.peer_delivery_verified;
        const sourceGeneration = stage === 'first_pass' ? binding.creation_generation : binding.peer_generation;
        return terminal(turn) && delivered ? [{ role: binding.role, session_id: binding.session_id, source_generation: sourceGeneration, stage, ...turn }] : [];
    }));
}
export function specialistRoleIndex(value: SpecialistSources): readonly unknown[] {
    if (!authentic.has(value))
        return specialistInvalid();
    return value.bindings.map(binding => ({ role: binding.role, session_id: binding.session_id, lifecycle_id: binding.lifecycle_id,
        creation_generation: binding.creation_generation, creation_result_verified: binding.creation_result_verified,
        first_pass: { reason: binding.first_pass?.reason ?? null, end_seq: binding.first_pass?.end_seq ?? null,
            delivery_verified: binding.first_delivery_verified }, peer_generation: binding.peer_generation,
        peer_review: { reason: binding.peer_review?.reason ?? null, end_seq: binding.peer_review?.end_seq ?? null,
            delivery_verified: binding.peer_delivery_verified } }));
}
export function assertSpecialistSourceIdentity(value: SpecialistSources, binding: SpecialistSources['identity']): void {
    const expected = { runId: binding.runId, requestHash: binding.requestHash, sessionId: binding.sessionId, generation: binding.generation };
    if (!authentic.has(value) || nativeCensusCanonical(value.identity) !== nativeCensusCanonical(expected))
        return specialistInvalid();
}
export function assertSpecialistsReady(value: SpecialistSources | undefined, binding: SpecialistSources['identity']): void {
    if (!value || !authentic.has(value) || value.bindings.length !== 2 || !value.all_started_turns_terminal
        || !value.live_all_started_turns_terminal
        || value.bindings.some(binding => !binding.creation_result_verified || !binding.first_delivery_verified
            || !binding.peer_delivery_verified || !terminal(binding.first_pass) || !terminal(binding.peer_review)))
        return specialistInvalid();
    assertSpecialistSourceIdentity(value, binding);
    if (!currentBySources.get(value)?.completion())
        return specialistInvalid();
}
export function assertSpecialistRecipientCurrent(value: SpecialistSources, childId: string): void {
    if (!authentic.has(value) || !currentBySources.has(value))
        return specialistInvalid();
    currentBySources.get(value)!.delivery(childId);
}
export function specialistCompletionCurrent(value: SpecialistSources): boolean {
    if (!authentic.has(value))
        return false;
    return currentBySources.get(value)?.completion() === true;
}
export function specialistFirstPassOriginals(value: SpecialistSources): readonly unknown[] {
    if (!authentic.has(value) || value.bindings.length !== 2
        || value.bindings.some(binding => !binding.first_delivery_verified || !terminal(binding.first_pass)))
        return specialistInvalid();
    return value.bindings.map(binding => ({ role: binding.role, session_id: binding.session_id, source_generation: binding.creation_generation, stage: 'first_pass', ...binding.first_pass! }));
}
export function qualifySpecialistDeliveries(value: SpecialistSources, verified: readonly {
    role: SpecialistName;
    first: boolean;
    peer: boolean;
}[]): SpecialistSources {
    if (!authentic.has(value) || verified.length !== value.bindings.length)
        return specialistInvalid();
    const bindings = value.bindings.map(binding => {
        const matches = verified.filter(row => row.role === binding.role);
        if (matches.length !== 1)
            return specialistInvalid();
        return { ...binding, first_delivery_verified: matches[0]!.first, peer_delivery_verified: matches[0]!.peer };
    });
    const qualified = freeze({ ...value, bindings });
    authentic.add(qualified);
    const freshness = currentBySources.get(value);
    if (freshness)
        currentBySources.set(qualified, freshness);
    nativeBySources.set(qualified, nativeBySources.get(value)!);
    return qualified;
}
