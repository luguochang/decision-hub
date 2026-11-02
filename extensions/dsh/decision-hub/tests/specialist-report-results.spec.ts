import { expect, it } from 'vitest';
import { completeFirsts } from './specialist-fixture.js';
import { readNativeTurn } from '../src/host/specialist-native.js';
async function reports() {
    const f = await completeFirsts(), id = 'child-positioning', events = f.children.get(id)!;
    const read = () => readNativeTurn(events, f.root, id, events.find(event => event.type === 'user/message')!.seq, f.root.find(event => event.type === 'tool/call' && event.data.callId === 'create-positioning')!.seq);
    return { f, id, events, read };
}
it.each([false, true])('keeps only successful report/final originals after same-turn failure, invalid args=%s', async (invalidArgs) => {
    const args = invalidArgs ? { wrong_key: 'invalid schema' } : { output: 'failed private body' };
    const k = await reports(), call = { type: 'tool/call', seq: 0, time: 1, data: { callId: 'failed-report', name: 'report', arguments: args } };
    const result = { type: 'tool/result', seq: 0, time: 2, data: { message: { content: [{ type: 'tool-result', toolCallId: 'failed-report', isError: true, content: [{ type: 'text', text: 'failed private detail' }] }] } } };
    k.events.splice(5, 0, call, result);
    k.events.forEach((event, index) => event.seq = index);
    const turn = k.read();
    expect(turn.reason).toBe('completed');
    expect(turn.outputs.map(row => row.kind)).toEqual(['report', 'final']);
    expect(turn.failed_report_calls).toEqual([{ call_id: 'failed-report', child_seq: 5, result_seq: 6, result_sha256: expect.stringMatching(/^[a-f0-9]{64}$/) }]);
    expect(JSON.stringify(turn)).not.toContain('failed private');
});
it('allows a completed original final without promoting a failed report body to a delivered original', async () => {
    const k = await reports(), result = k.events.find(event => event.type === 'tool/result')!;
    const block = (result.data.message as {
        content: {
            isError: boolean;
        }[];
    }).content[0]!;
    block.isError = true;
    k.f.root.splice(k.f.root.findIndex(event => event.data.id === 'report-message-positioning'), 1);
    k.f.root.forEach((event, index) => event.seq = index);
    const turn = k.read();
    expect(turn.outputs.map(row => row.kind)).toEqual(['final']);
    expect(turn.failed_report_calls).toHaveLength(1);
    expect(turn.settled_seq).not.toBeNull();
});
it('retains a missing result as not ready even if the turn has a final', async () => {
    const k = await reports();
    k.events.splice(k.events.findIndex(event => event.type === 'tool/result'), 1);
    k.events.forEach((event, index) => event.seq = index);
    expect(k.read().settled_seq).toBeNull();
});
it('rejects ambiguous duplicate result blocks rather than choosing a later successful report', async () => {
    const k = await reports(), result = structuredClone(k.events.find(event => event.type === 'tool/result')!);
    k.events.splice(k.events.length - 1, 0, result);
    k.events.forEach((event, index) => event.seq = index);
    expect(k.read).toThrow('research_provider_native_context_invalid');
});
it('does not replace an actually failed first turn with a later success', async () => {
    const k = await reports();
    k.events.find(event => event.type === 'turn/end')!.data.reason = { kind: 'error' };
    k.f.add(k.events, 'turn/start', { turn: 1 });
    k.f.add(k.events, 'turn/end', { turn: 1, reason: { kind: 'completed' } });
    expect(k.read().reason).toBe('error');
    expect(k.read().outputs).toEqual([]);
});
