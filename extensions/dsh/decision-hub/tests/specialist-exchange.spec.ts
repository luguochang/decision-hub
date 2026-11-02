import { expect, it } from 'vitest';
import { completeFirsts, completePeers, fixture } from './specialist-fixture.js';
import { assertSpecialistsReady, specialistCompletedOutputs, specialistFirstPassOriginals } from '../src/host/specialist-sources.js';
import { specialistContextProjection, verifySpecialistContext } from '../src/host/specialist-context.js';
import { parseSpecialistSelector, specialistNames } from '../src/host/specialist-policy.js';
import { nativeCensusCanonical } from '../src/host/native-conversation-census.js';
import { deterministicIds } from '../src/host/session-correlation.js';
import type { UserMessage } from '@deepseek-ai/dsh-session';
it('binds exact first users before the Root creation result arrives', async () => {
    const f = fixture();
    f.root.splice(4);
    const sources = await f.source();
    expect(sources.bindings).toHaveLength(2);
    expect(sources.bindings.every(row => row.creation_result_verified === false)).toBe(true);
    expect(() => assertSpecialistsReady(sources, f.binding)).toThrow();
    const macro = specialistContextProjection(f.context(sources, 'child-macro_liquidity')).body as Record<string, unknown>;
    expect((macro.frozen_material_original as {
        role: string;
    }).role).toBe('macro_liquidity_context');
    expect(macro.first_pass_originals).toEqual([]);
    expect(macro.evidence_requirements).toEqual([]);
    expect(JSON.stringify(macro)).not.toContain('Root fresh acquisition');
});
it('ships only the own group and exact target originals during independent first passes', async () => {
    const f = fixture(), sources = await f.source();
    for (const role of specialistNames) {
        const body = specialistContextProjection(f.context(sources, 'child-' + role)).body as Record<string, unknown>;
        expect((body.target_originals as {
            role: string;
        }[]).map(row => row.role).sort()).toEqual(['anchor_rule', 'candidate_target']);
        expect((body.frozen_material_original as {
            role: string;
        }).role).toBe(role === 'positioning' ? 'positioning_conditional' : 'macro_liquidity_context');
        expect(body.first_pass_originals).toEqual([]);
        expect(body.execution_budget).toEqual(f.req.execution_budget);
        if (role === 'positioning')
            expect(body.evidence_requirements).toEqual(f.req.evidence_requirements);
    }
});
it('keeps complete report and final as independent exact originals', async () => {
    const f = await completeFirsts(), sources = f.qualify(await f.source()), outputs = specialistFirstPassOriginals(sources) as {
        outputs: {
            kind: string;
            text: string;
        }[];
    }[];
    expect(outputs).toHaveLength(2);
    for (const output of outputs)
        expect(output.outputs.map(row => row.kind)).toEqual(['report', 'final']);
    expect(JSON.stringify(outputs)).toContain('complete original first report positioning');
    expect(() => assertSpecialistsReady(sources, f.binding)).toThrow();
});
it('qualifies only both exact original-session peers with full opposite material', async () => {
    const f = await completePeers(), sources = f.qualify(await f.source());
    expect(() => assertSpecialistsReady(sources, f.binding)).not.toThrow();
    expect(specialistCompletedOutputs(sources)).toHaveLength(4);
    const body = specialistContextProjection(f.context(sources, 'child-positioning')).body as Record<string, unknown>;
    expect((body.frozen_material_original as {
        role: string;
    }).role).toBe('macro_liquidity_context');
    expect(body.first_pass_originals).toHaveLength(2);
});
it('rejects same selector duplicated as another actual Root creation call', async () => {
    const f = fixture(), call = f.root.find(row => row.type === 'tool/call')!;
    f.add(f.root, 'tool/call', { ...call.data, callId: 'duplicate-create' });
    await expect(f.source()).rejects.toThrow();
});
it('rejects foreign parent/lifecycle and a changed first prompt', async () => {
    const f = fixture();
    f.descriptors[0]!.parentSessionId = 'other-root';
    await expect(f.source()).rejects.toThrow();
    const other = fixture();
    other.children.get('child-positioning')![3]!.data.content = [{ type: 'text', text: 'unbound free brief' }];
    const state = await other.source();
    expect(() => assertSpecialistsReady(state, other.binding)).toThrow();
});
it('never picks a later completed turn over a failed first started turn', async () => {
    const f = await completeFirsts(), events = f.children.get('child-macro_liquidity')!;
    events.find(row => row.type === 'turn/end')!.data.reason = { kind: 'error' };
    f.add(events, 'turn/start', { turn: 1 });
    f.add(events, 'turn/end', { turn: 1, reason: { kind: 'completed' } });
    const sources = f.qualify(await f.source());
    expect(sources.bindings.find(row => row.role === 'macro_liquidity')!.first_pass!.reason).toBe('error');
    expect(() => assertSpecialistsReady(sources, f.binding)).toThrow();
});
it('rejects a peer call issued before both actual Root settled notices', async () => {
    const f = await completePeers(), call = f.root.find(row => row.type === 'tool/call' && row.data.callId === 'peer-macro_liquidity')!;
    call.seq = 3;
    await expect(f.source()).rejects.toThrow();
});
it('rejects Root-added peer prose or unknown selector fields', async () => {
    const f = await completePeers(), events = f.children.get('child-positioning')!, peer = events.find(row => row.type === 'user/message' && (row.data.source as {
        kind?: string;
    }).kind === 'coordinator')!;
    peer.data.content = [{ type: 'text', text: f.selectors.peer_review[1]!.selector + '\nRoot fresh acquisition 123' }];
    await expect(f.source()).rejects.toThrow();
    expect(() => parseSpecialistSelector(nativeCensusCanonical({ ...JSON.parse(f.selectors.first_pass[0]!.selector), extra: 1 }), f.template.policy)).toThrow();
});
it('rejects macro acquisition, peer acquisition and unapproved extra tools', async () => {
    const f = await completeFirsts(), events = f.children.get('child-macro_liquidity')!;
    events.splice(5, 0, { type: 'tool/call', seq: 5, time: 1, data: { callId: 'forbidden', name: 'decision_hub_research', arguments: { capability_id: 'official.macro' } } });
    events.forEach((row, index) => row.seq = index);
    await expect(f.source()).rejects.toThrow();
});
it('uses pinned native prefixes when a child legitimately advances before Provider input', async () => {
    const f = fixture(), before = await f.source(), prefixes = structuredClone(before.prefixes);
    const completed = await completeFirsts(f);
    const snapshot = await completed.source(prefixes);
    expect(snapshot.bindings.every(row => row.first_pass?.end_seq === null)).toBe(true);
    expect(snapshot.all_started_turns_terminal).toBe(false);
    expect(snapshot.live_all_started_turns_terminal).toBe(true);
    expect(() => assertSpecialistsReady(snapshot, f.binding)).toThrow();
});
it('rejects modified, duplicated or unobserved declared prefixes', async () => {
    const f = fixture(), before = await f.source(), wrong = before.prefixes.map(row => ({ ...row }));
    wrong[0]!.eventsHash = 'f'.repeat(64);
    await expect(f.source(wrong)).rejects.toThrow();
    await expect(f.source([...before.prefixes, before.prefixes[0]!])).rejects.toThrow();
});
it('checks final actual Provider options and rejects missing or edited original data', async () => {
    const f = await completePeers(), sources = f.qualify(await f.source()), events = f.children.get('child-positioning')!;
    const marker = events.filter(row => row.type === 'user/message' && (row.data.source as {
        plugin?: string;
    }).plugin === 'decision-hub-specialist-context').at(-1)!.data as unknown as UserMessage;
    const session = { id: 'child-positioning', header: { parentSession: f.binding.sessionId }, events };
    const options = { sessionId: 'child-positioning', provider: 'provider', model: 'model', messages: [marker] };
    expect(() => verifySpecialistContext(f.context(sources, 'child-positioning'), session, options as Parameters<typeof verifySpecialistContext>[2])).not.toThrow();
    const changed = structuredClone(options);
    (changed.messages[0]!.content as {
        text: string;
    }[])[1]!.text += ' ';
    expect(() => verifySpecialistContext(f.context(sources, 'child-positioning'), session, changed as Parameters<typeof verifySpecialistContext>[2])).toThrow();
    expect(() => verifySpecialistContext(f.context(sources, 'child-positioning'), session, { ...options, messages: [] } as Parameters<typeof verifySpecialistContext>[2])).toThrow();
});
it('keeps source generation one under the existing same-Root repair command', async () => {
    const f = await completePeers();
    f.binding.generation = 2;
    f.add(f.root, 'user/message', f.message('repair', 'original canonical request with bounded repair', { kind: 'user', rpcId: deterministicIds(f.binding.runId, f.binding.requestHash, 2).requestId }));
    const sources = f.qualify(await f.source());
    expect((specialistCompletedOutputs(sources) as {
        source_generation: number;
    }[]).every(row => row.source_generation === 1)).toBe(true);
    const body = specialistContextProjection(f.context(sources, 'child-positioning')).body as {
        generation: number;
    };
    expect(body.generation).toBe(1);
});
