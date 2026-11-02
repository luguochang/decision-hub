import { expect, it } from 'vitest';
import { assertSpecialistMaterialBudget } from '../src/host/specialist-frozen-materials.js';
import { specialistRootFields } from '../src/host/specialist-root-context.js';
import { nativeCensusCanonical } from '../src/host/native-conversation-census.js';
import { completeFirsts, completePeers, fixture } from './specialist-fixture.js';
import { makeSpecialistContextMessage } from '../src/host/specialist-context.js';
it('accepts the exact UTF-8 256000 attachment boundary and rejects one extra byte', () => {
    const value = { frozen_originals: [{ body_json: '中' }], completed_outputs: [], padding: '' };
    const overhead = Buffer.byteLength(nativeCensusCanonical(value), 'utf8');
    value.padding = 'a'.repeat(256000 - overhead);
    expect(Buffer.byteLength(nativeCensusCanonical(value), 'utf8')).toBe(256000);
    expect(() => assertSpecialistMaterialBudget(value)).not.toThrow();
    value.padding += 'a';
    expect(() => assertSpecialistMaterialBudget(value)).toThrow();
});
function replaceReport(f: Awaited<ReturnType<typeof completeFirsts>>, role: string, peer: boolean, text: string) {
    const id = (peer ? 'peer-report-' : 'report-') + role, events = f.children.get('child-' + role)!;
    events.find(event => event.type === 'tool/call' && event.data.callId === id)!.data.arguments = { output: text };
    const root = f.root.find(event => event.type === 'user/message' && event.data.id === (peer ? 'peer-report-message-' : 'report-message-') + role)!;
    root.data.content = [{ type: 'text', text: 'Background subagent child-' + role + ' reported:\n' + text }];
}
it('rejects a Root material packet when exact completed original text exceeds the aggregate bound', async () => {
    const f = await completePeers();
    replaceReport(f, 'positioning', true, '中'.repeat(86000));
    const sources = f.qualify(await f.source()), context = { binding: f.binding, specialists: { template: f.template, sources } };
    expect(() => specialistRootFields(context as unknown as Parameters<typeof specialistRootFields>[0])).toThrow();
});
it('rejects oversized child peer originals without truncating any report', async () => {
    const f = await completeFirsts();
    replaceReport(f, 'positioning', false, '中'.repeat(86000));
    await expect(completePeers(f)).rejects.toThrow();
});
async function addAcquisition(f: ReturnType<typeof fixture>, requirement: string, argsAsString = false) {
    const events = f.children.get('child-positioning')!;
    const sources = await f.source();
    f.add(events, 'user/message', makeSpecialistContextMessage(f.context(sources, 'child-positioning')) as unknown as Record<string, unknown>);
    const args = { capability_id: 'market.derivatives', requirement_id: requirement, query: 'exact synthetic check' };
    f.add(events, 'tool/call', { callId: 'owned-acq', name: 'decision_hub_research', arguments: argsAsString ? JSON.stringify(args) : args });
}
it.each([false, true])('accepts the canonical owned requirement in native args (string=%s)', async (argsAsString) => {
    const f = fixture();
    await addAcquisition(f, 'derivatives_crowding', argsAsString);
    const awaitableSource = await f.source();
    expect(() => f.qualify(awaitableSource)).not.toThrow();
});
it('refuses to qualify a Root-owned acquisition as a positioning contribution', async () => {
    const f = fixture();
    await addAcquisition(f, 'macro_transmission');
    const sources = await f.source();
    expect(() => f.qualify(sources)).toThrow();
});
it('does not invent ownership when the exact original requirement is absent', async () => {
    const f = fixture();
    f.req.evidence_requirements = [];
    await addAcquisition(f, 'derivatives_crowding');
    const sources = await f.source();
    expect(() => f.qualify(sources)).toThrow();
});
