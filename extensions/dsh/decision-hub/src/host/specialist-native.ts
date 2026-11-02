import type { SessionEventLike } from './dsh-public.js';
import { nativeCensusCanonical } from './native-conversation-census.js';
import { specialistInvalid, specialistTextHash } from './specialist-frozen-materials.js';
export type NativeCall = {
    readonly event: SessionEventLike;
    readonly id: string;
    readonly name: string;
    readonly args: Record<string, unknown>;
};
export type NativeOutput = {
    readonly kind: 'report' | 'final';
    readonly text: string;
    readonly sha256: string;
    readonly child_seq: number;
    readonly root_seq: number;
    readonly message_id: string;
};
export type NativeTurn = {
    readonly started_seq: number;
    readonly end_seq: number | null;
    readonly reason: string | null;
    readonly outputs: readonly NativeOutput[];
    readonly settled_seq: number | null;
    readonly failed_report_calls: readonly {
        call_id: string;
        child_seq: number;
        result_seq: number;
        result_sha256: string;
    }[];
};
export function nativeRecord(value: unknown): Record<string, unknown> {
    if (value === null || typeof value !== 'object' || Array.isArray(value))
        return specialistInvalid();
    return value as Record<string, unknown>;
}
function rows(value: unknown): Record<string, unknown>[] {
    if (Array.isArray(value))
        return value.flatMap(rows);
    if (value === null || typeof value !== 'object')
        return [];
    const row = value as Record<string, unknown>;
    return [row, ...Object.values(row).flatMap(rows)];
}
export function messageText(data: Record<string, unknown>): string {
    const content = data.content;
    if (!Array.isArray(content) || content.some(block => nativeRecord(block).type !== 'text'
        || typeof nativeRecord(block).text !== 'string'))
        return specialistInvalid();
    return content.map(block => nativeRecord(block).text as string).join('\n');
}
export function nativeCalls(events: readonly SessionEventLike[]): NativeCall[] {
    return events.filter(event => event.type === 'tool/call').map(event => {
        const data = event.data, id = data.callId, name = data.name ?? data.toolName;
        const args = typeof data.arguments === 'string' ? JSON.parse(data.arguments) : data.arguments;
        if (typeof id !== 'string' || !id || typeof name !== 'string' || !name)
            return specialistInvalid();
        return { event, id, name, args: nativeRecord(args) };
    });
}
function resultBlocks(events: readonly SessionEventLike[], callId: string): Record<string, unknown>[] {
    return events.filter(event => event.type === 'tool/result' || event.type === 'tool/call-result')
        .flatMap(event => rows(event.data)).filter(row => row.type === 'tool-result' && row.toolCallId === callId);
}
export function successfulResultText(events: readonly SessionEventLike[], callId: string): string | null {
    const blocks = resultBlocks(events, callId);
    if (blocks.length === 0)
        return null;
    if (blocks.length !== 1 || blocks[0]!.isError !== false)
        return specialistInvalid();
    return messageText(blocks[0]!);
}
export function verifyChildCreationResult(root: readonly SessionEventLike[], call: NativeCall, childId: string): boolean {
    const text = successfulResultText(root, call.id);
    if (text === null)
        return false;
    if (text !== 'started subagent ' + childId)
        return specialistInvalid();
    return true;
}
function finalText(events: readonly SessionEventLike[]): {
    seq: number;
    text: string;
} | null {
    const candidate = events.filter(event => event.type === 'assistant/message').at(-1);
    if (!candidate)
        return null;
    const data = typeof candidate.data.message === 'object' ? nativeRecord(candidate.data.message) : candidate.data;
    if (!Array.isArray(data.content))
        return specialistInvalid();
    const blocks = data.content.filter(block => nativeRecord(block).type === 'text');
    if (blocks.length === 0)
        return null;
    return { seq: candidate.seq, text: messageText({ content: blocks }) };
}
function reportOutputs(child: readonly SessionEventLike[], root: readonly SessionEventLike[], childId: string): {
    outputs: NativeOutput[];
    failed_report_calls: NativeTurn['failed_report_calls'];
    complete: boolean;
} {
    const reports = nativeCalls(child).filter(call => call.name === 'report');
    const outputs: NativeOutput[] = [];
    const failures: {
        call_id: string;
        child_seq: number;
        result_seq: number;
        result_sha256: string;
    }[] = [];
    for (const call of reports) {
        const blocks = resultBlocks(child, call.id);
        if (blocks.length === 1 && blocks[0]!.isError === true) {
            const result = child.find(event => resultBlocks([event], call.id).length !== 0)!;
            failures.push({ call_id: call.id, child_seq: call.event.seq, result_seq: result.seq, result_sha256: specialistTextHash(nativeCensusCanonical(blocks[0])) });
            continue;
        }
        if (Object.keys(call.args).join(',') !== 'output' || typeof call.args.output !== 'string')
            return specialistInvalid();
        const result = successfulResultText(child, call.id);
        if (result === null)
            return { outputs, failed_report_calls: failures, complete: false };
        const messageId = result.match(/^report accepted by the agent that started you as message ([A-Za-z0-9_-]{1,256})$/)?.[1];
        if (!messageId)
            return specialistInvalid();
        const received = root.filter(event => event.type === 'user/message' && event.data.id === messageId);
        if (received.length === 0)
            return { outputs, failed_report_calls: failures, complete: false };
        if (received.length !== 1)
            return specialistInvalid();
        const message = received[0]!, source = nativeRecord(message.data.source);
        const expected = 'Background subagent ' + childId + ' reported:\n' + call.args.output;
        if (source.kind !== 'subagent-report' || source.form !== 'relay' || source.senderSessionId !== childId
            || messageText(message.data) !== expected)
            return specialistInvalid();
        outputs.push({ kind: 'report', text: call.args.output, sha256: specialistTextHash(call.args.output),
            child_seq: call.event.seq, root_seq: message.seq, message_id: messageId });
    }
    return { outputs, failed_report_calls: failures, complete: true };
}
/** The bound first actual started turn is fixed; failed attempts are never skipped. */
export function readNativeTurn(child: readonly SessionEventLike[], root: readonly SessionEventLike[], childId: string, inputSeq: number, afterRootSeq: number): NativeTurn {
    const starts = child.filter(event => event.type === 'turn/start' && event.seq <= inputSeq);
    const start = starts.at(-1);
    if (!start || typeof start.data.turn !== 'number')
        return specialistInvalid();
    const end = child.find(event => event.type === 'turn/end' && event.seq > start.seq && event.data.turn === start.data.turn);
    if (!end)
        return { started_seq: start.seq, end_seq: null, reason: null, outputs: [], settled_seq: null, failed_report_calls: [] };
    const reason = nativeRecord(end.data.reason).kind;
    if (typeof reason !== 'string')
        return specialistInvalid();
    if (reason !== 'completed')
        return { started_seq: start.seq, end_seq: end.seq, reason, outputs: [], settled_seq: null, failed_report_calls: [] };
    const phase = child.filter(event => event.seq >= start.seq && event.seq <= end.seq);
    const report = reportOutputs(phase, root, childId);
    if (!report.complete)
        return { started_seq: start.seq, end_seq: end.seq, reason, outputs: [], settled_seq: null, failed_report_calls: report.failed_report_calls };
    const outputs = report.outputs;
    const final = finalText(phase);
    const notices = root.filter(event => event.type === 'user/message' && event.seq > afterRootSeq
        && nativeRecord(event.data.source).kind === 'subagent-settled'
        && nativeRecord(event.data.source).senderSessionId === childId);
    const notice = notices[0];
    if (!notice)
        return { started_seq: start.seq, end_seq: end.seq, reason, outputs, settled_seq: null, failed_report_calls: report.failed_report_calls };
    const contents = notice.data.content;
    if (!Array.isArray(contents) || nativeRecord(notice.data.source).form !== 'notice')
        return specialistInvalid();
    const suffix = final === null ? 'It left no closing message.' : 'Its closing message:\n' + final.text;
    const noticeText = messageText(notice.data);
    if (!noticeText.endsWith('\n' + suffix))
        return specialistInvalid();
    if (final)
        outputs.push({ kind: 'final', text: final.text, sha256: specialistTextHash(final.text), child_seq: final.seq,
            root_seq: notice.seq, message_id: String(notice.data.id) });
    if (outputs.length === 0)
        return specialistInvalid();
    return { started_seq: start.seq, end_seq: end.seq, reason, outputs, settled_seq: notice.seq, failed_report_calls: report.failed_report_calls };
}
export function assertNativeToolScope(events: readonly SessionEventLike[], macro: boolean, peer: boolean): void {
    for (const call of nativeCalls(events)) {
        if (['skill', 'report', 'todo'].includes(call.name))
            continue;
        const acquisition = call.name.endsWith('decision_hub_research') || call.name.endsWith('research_capability_execute');
        if (!acquisition || macro || peer)
            return specialistInvalid();
    }
}
export function checkedNativeEvents(raw: readonly SessionEventLike[]): readonly SessionEventLike[] {
    const encoded = nativeCensusCanonical(raw);
    if (raw.length > 50000 || raw.some((event, index) => event.seq !== index || !Number.isSafeInteger(event.time))
        || Buffer.byteLength(encoded, 'utf8') > 8388608)
        return specialistInvalid();
    return JSON.parse(encoded) as SessionEventLike[];
}
