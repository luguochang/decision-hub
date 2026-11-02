import type { DecisionReviewOriginalsV1, ResearchSessionRequest } from '@decision-hub/contracts-ts';
import type { UserMessage } from '@deepseek-ai/dsh-session';
import type { CancellationBinding } from './command-cancellation.js';
import type { ModelAgentLineage, ModelDispatchOptions, NativeTokenMeterPublic, SessionControllerPublic, SessionEventLike } from './dsh-public.js';
import type { RetainedDispatchLink } from './retained-context.js';
import { nativeCensusCanonical, type NativeResearchSourceDescriptor } from './native-conversation-census.js';
import { readSpecialistFrozenMaterials, readSpecialistTargetOriginals, specialistHash, specialistInvalid, type SpecialistOriginal } from './specialist-frozen-materials.js';
import { readSpecialistPolicy, specialistPolicyEnabled, type SpecialistPolicy } from './specialist-policy.js';
import { declaredSpecialistPrefixes, readSpecialistSources, specialistBindingFor, assertSpecialistRecipientCurrent, type SpecialistSources, type SpecialistFreshness } from './specialist-sources.js';
import { qualifySpecialistNativeDeliveries, retainSpecialistContext, verifySpecialistContext, type SpecialistContextInput } from './specialist-context.js';
export interface SpecialistTemplate {
    readonly policy: SpecialistPolicy;
    readonly request: ResearchSessionRequest;
    readonly request_hash: string;
    readonly originals: readonly SpecialistOriginal[];
    readonly target_originals: readonly DecisionReviewOriginalsV1['originals'][number][];
}
export type ActiveSpecialistRoot = {
    readonly agent: ModelAgentLineage;
    readonly binding: CancellationBinding;
    readonly plugin_hash: string;
};
export interface SpecialistServices {
    active(agent: ModelAgentLineage, signal: AbortSignal, link?: RetainedDispatchLink): Promise<ActiveSpecialistRoot | undefined>;
    current(active: ActiveSpecialistRoot): void;
    load(active: ActiveSpecialistRoot, signal: AbortSignal): Promise<SpecialistTemplate | undefined>;
    descriptors(active: ActiveSpecialistRoot): readonly NativeResearchSourceDescriptor[];
    freshness(active: ActiveSpecialistRoot, descriptors: readonly NativeResearchSourceDescriptor[]): SpecialistFreshness;
    readonly controller: Pick<SessionControllerPublic, 'inspect'>;
    readonly tokenMeter: () => NativeTokenMeterPublic | undefined;
}
const templates = new WeakSet<object>();
export function assertSpecialistTemplate(value: SpecialistTemplate): void {
    if (!templates.has(value))
        return specialistInvalid();
}
function frozen<T>(value: T): T {
    if (value !== null && typeof value === 'object') {
        Object.values(value).forEach(frozen);
        Object.freeze(value);
    }
    return value;
}
export function makeSpecialistTemplate(prompt: string, request: ResearchSessionRequest, requestHash: string, catalog: DecisionReviewOriginalsV1): SpecialistTemplate | undefined {
    if (!specialistPolicyEnabled(prompt))
        return undefined;
    const identity = { runId: request.run_id, requestHash };
    const originals = readSpecialistFrozenMaterials(catalog, identity, request.pit_cutoff_at);
    const targetOriginals = readSpecialistTargetOriginals(catalog, identity, request.pit_cutoff_at);
    const policy = readSpecialistPolicy(prompt, request, requestHash, originals);
    if (!policy)
        return specialistInvalid();
    const value = frozen({ policy, request: structuredClone(request), request_hash: requestHash,
        originals: structuredClone(originals), target_originals: structuredClone(targetOriginals) });
    templates.add(value);
    return value;
}
function templateKey(active: ActiveSpecialistRoot): string {
    return nativeCensusCanonical({ root: active.binding.sessionId, run: active.binding.runId, generation: active.binding.generation,
        request: active.binding.requestHash, plugin: active.plugin_hash });
}
function validTemplate(template: SpecialistTemplate, active: ActiveSpecialistRoot): void {
    if (!templates.has(template) || template.request.run_id !== active.binding.runId
        || template.request_hash !== active.binding.requestHash)
        return specialistInvalid();
}
function dataInput(template: SpecialistTemplate, active: ActiveSpecialistRoot, sources: SpecialistSources): Omit<SpecialistContextInput, 'child_session_id'> {
    return { root_session_id: active.binding.sessionId, generation: active.binding.generation, request: template.request,
        request_hash: template.request_hash, policy: template.policy, originals: template.originals,
        target_originals: template.target_originals, sources };
}
/** Cache immutable data only; each use re-enters fresh Host authorization and native proof. */
export class SpecialistExchangeCoordinator {
    private readonly cache = new Map<string, SpecialistTemplate | undefined>();
    private readonly loading = new Map<string, Promise<SpecialistTemplate | undefined>>();
    private readonly rootsByChild = new Map<string, string>();
    private readonly needsAuthentication = new Set<string>();
    private readonly disposalEpochs = new Map<string, number>();
    constructor(private readonly services: SpecialistServices) { }
    private potential(agent: ModelAgentLineage, messages: readonly UserMessage[] = []): boolean {
        if (agent.session?.events?.some(event => event.type === 'subagent/descriptor'
            && 'label' in event.data && typeof event.data.label === 'string' && event.data.label.startsWith('decision-hub-specialist:')))
            return true;
        const actual = agent.session?.events?.filter(event => event.type === 'user/message'
            && (event.data as {
                source?: {
                    kind?: unknown;
                };
            }).source?.kind === 'user').at(0)?.data as {
            content?: unknown;
        } | undefined;
        const candidate = actual ?? messages.find(message => message.source.kind === 'user');
        const content = candidate?.content;
        if (!Array.isArray(content) || content.length !== 1 || typeof content[0]?.text !== 'string')
            return false;
        try {
            return JSON.parse(content[0].text).schema_version === 'decision-hub-specialist-selector.v1';
        }
        catch {
            return false;
        }
    }
    remember(active: ActiveSpecialistRoot, template: SpecialistTemplate | undefined): void {
        this.services.current(active);
        const key = templateKey(active);
        if (template)
            validTemplate(template, active);
        if (this.cache.has(key) && specialistHash(this.cache.get(key) ?? null) !== specialistHash(template ?? null))
            return specialistInvalid();
        this.cache.set(key, template);
    }
    forget(sessionId: string): void {
        this.disposalEpochs.set(sessionId, (this.disposalEpochs.get(sessionId) ?? 0) + 1);
        this.needsAuthentication.add(sessionId);
        const root = this.rootsByChild.get(sessionId);
        if (root) {
            this.rootsByChild.delete(sessionId);
            this.needsAuthentication.add(sessionId);
        }
        for (const key of this.cache.keys())
            if (nativeCensusCanonical(JSON.parse(key).root) === nativeCensusCanonical(sessionId))
                this.cache.delete(key);
        for (const key of this.loading.keys())
            if (JSON.parse(key).root === sessionId)
                this.loading.delete(key);
    }
    private epoch(sessionId: string): number { return this.disposalEpochs.get(sessionId) ?? 0; }
    private operationCurrent(active: ActiveSpecialistRoot, childId: string, rootEpoch: number, childEpoch: number): void {
        this.services.current(active);
        if (this.epoch(active.binding.sessionId) !== rootEpoch || this.epoch(childId) !== childEpoch)
            return specialistInvalid();
    }
    private async template(active: ActiveSpecialistRoot, childId: string, signal: AbortSignal): Promise<SpecialistTemplate | undefined> {
        this.services.current(active);
        signal.throwIfAborted();
        const key = templateKey(active), force = this.needsAuthentication.has(childId);
        const rootEpoch = this.epoch(active.binding.sessionId), childEpoch = this.epoch(childId);
        if (this.cache.has(key) && !force)
            return this.cache.get(key);
        let pending = this.loading.get(key);
        if (!pending) {
            pending = this.services.load(active, signal).then(template => {
                signal.throwIfAborted();
                this.services.current(active);
                if (this.epoch(active.binding.sessionId) !== rootEpoch)
                    return specialistInvalid();
                this.remember(active, template);
                return template;
            });
            this.loading.set(key, pending);
        }
        try {
            const value = await pending;
            signal.throwIfAborted();
            this.services.current(active);
            this.operationCurrent(active, childId, rootEpoch, childEpoch);
            this.needsAuthentication.delete(childId);
            return value;
        }
        finally {
            if (this.loading.get(key) === pending)
                this.loading.delete(key);
        }
    }
    async sources(template: SpecialistTemplate, active: ActiveSpecialistRoot, signal: AbortSignal, pending?: {
        child_id: string;
        messages: readonly Record<string, unknown>[];
    }, declaredMessages?: readonly unknown[], rootEvents?: readonly SessionEventLike[]): Promise<SpecialistSources> {
        validTemplate(template, active);
        this.services.current(active);
        signal.throwIfAborted();
        const descriptors = this.services.descriptors(active), freshness = this.services.freshness(active, descriptors);
        const root = rootEvents ?? active.agent.session?.events;
        if (!root)
            return specialistInvalid();
        const originalRoot = nativeCensusCanonical(root);
        const declared = declaredMessages === undefined ? undefined
            : declaredSpecialistPrefixes(root as Parameters<typeof declaredSpecialistPrefixes>[0], declaredMessages, active.binding);
        const sources = await readSpecialistSources({ root_session_id: active.binding.sessionId, run_id: active.binding.runId,
            request_hash: active.binding.requestHash, generation: active.binding.generation,
            root: root as Parameters<typeof readSpecialistSources>[0]['root'], policy: template.policy, descriptors,
            controller: this.services.controller, signal, freshness, ...(pending ? { pending } : {}), ...(declared ? { declared } : {}) });
        signal.throwIfAborted();
        this.services.current(active);
        if (originalRoot !== nativeCensusCanonical(active.agent.session?.events?.slice(0, root.length)))
            return specialistInvalid();
        return qualifySpecialistNativeDeliveries(dataInput(template, active, sources));
    }
    async preStep(agent: ModelAgentLineage, messages: readonly UserMessage[], signal: AbortSignal): Promise<UserMessage | null> {
        if (!this.potential(agent, messages))
            return null;
        const active = await this.services.active(agent, signal);
        if (!active)
            return null;
        const rootEpoch = this.epoch(active.binding.sessionId), childEpoch = this.epoch(agent.id);
        const template = await this.template(active, agent.id, signal);
        if (!template)
            return null;
        const sources = await this.sources(template, active, signal, { child_id: agent.id, messages: messages as unknown as Record<string, unknown>[] });
        this.operationCurrent(active, agent.id, rootEpoch, childEpoch);
        if (!specialistBindingFor(sources, agent.id))
            return specialistInvalid();
        this.rootsByChild.set(agent.id, active.binding.sessionId);
        const session = agent.session;
        if (!session)
            return specialistInvalid();
        return retainSpecialistContext({ ...dataInput(template, active, sources), child_session_id: agent.id }, session, this.services.tokenMeter());
    }
    async verify(agent: ModelAgentLineage, options: ModelDispatchOptions, link: RetainedDispatchLink): Promise<(() => void) | undefined> {
        if (!this.potential(agent))
            return;
        const signal = options.signal ?? new AbortController().signal;
        const active = await this.services.active(agent, signal, link);
        if (!active)
            return;
        const rootEpoch = this.epoch(active.binding.sessionId), childEpoch = this.epoch(agent.id);
        const template = await this.template(active, agent.id, signal);
        if (!template)
            return;
        const sources = await this.sources(template, active, signal);
        this.operationCurrent(active, agent.id, rootEpoch, childEpoch);
        if (!specialistBindingFor(sources, agent.id))
            return specialistInvalid();
        if (!agent.session)
            return specialistInvalid();
        verifySpecialistContext({ ...dataInput(template, active, sources), child_session_id: agent.id }, agent.session, options);
        return () => { this.operationCurrent(active, agent.id, rootEpoch, childEpoch); assertSpecialistRecipientCurrent(sources, agent.id); };
    }
}
