import { expect, it } from 'vitest';
import type { Message } from '@deepseek-ai/dsh-llm';
import { fixture } from './specialist-fixture.js';
import { makeSpecialistContextMessage, retainSpecialistContext, verifySpecialistContext } from '../src/host/specialist-context.js';
import type { NativeSessionPublic, SessionEventLike } from '../src/host/dsh-public.js';
async function compacted() {
    const f = fixture(), sources = await f.source(), input = f.context(sources, 'child-positioning'), marker = makeSpecialistContextMessage(input);
    const events = f.children.get('child-positioning')!;
    f.add(events, 'user/message', marker as unknown as Record<string, unknown>);
    const surface: Message[] = [marker];
    const appended: {
        type: string;
        data: unknown;
        options: unknown;
    }[] = [];
    const session: NativeSessionPublic = { id: 'child-positioning', header: { parentSession: f.binding.sessionId }, events,
        deriveMessages: () => surface, append: ((type: string, data: Record<string, unknown>, options?: unknown) => {
            appended.push({ type, data, options });
            const event = f.add(events, type, data);
            if (type === 'user/message')
                surface.splice(0, surface.length, data as unknown as Message);
            return event;
        }) as unknown as NativeSessionPublic['append'] };
    return { f, input, marker, events, surface, appended, session };
}
it('restores the complete original after compaction removes the protected node', async () => {
    const c = await compacted();
    c.surface.splice(0);
    const result = retainSpecialistContext(c.input, c.session, undefined);
    expect(result).not.toBeNull();
    expect(JSON.stringify(result?.content)).toContain('positioning_conditional');
    expect(c.appended).toEqual([]);
});
it('replaces a real stale protected node through official prune and surface operations', async () => {
    const c = await compacted();
    const old = { ...structuredClone(c.marker), content: [{ type: 'text' as const, text: 'old protected stage' }] };
    c.events.find(event => event.type === 'user/message' && event.data.id === old.id)!.data = old as unknown as Record<string, unknown>;
    c.surface.splice(0, c.surface.length, old);
    const meter = { estimateMessage: () => 123 } as Parameters<typeof retainSpecialistContext>[2];
    expect(retainSpecialistContext(c.input, c.session, meter)).toBeNull();
    expect(c.appended.map(row => row.type)).toEqual(['compaction/prune', 'user/message']);
    expect(c.appended[0]!.data).toMatchObject({ shadowedTokenCount: 123 });
    expect(c.appended[1]!.options).toMatchObject({ surfaceOp: { op: 'replace' } });
    const current = c.f.context(await c.f.source(), c.input.child_session_id);
    expect(() => verifySpecialistContext(current, c.session, { sessionId: c.session.id, provider: 'mock', model: 'mock', messages: c.surface })).not.toThrow();
});
it('does not accept a forged surface-only protected node as native proof', async () => {
    const c = await compacted();
    c.surface.splice(0, c.surface.length, { ...c.marker, id: 'forged' as typeof c.marker.id });
    expect(() => retainSpecialistContext(c.input, c.session, undefined)).toThrow();
});
