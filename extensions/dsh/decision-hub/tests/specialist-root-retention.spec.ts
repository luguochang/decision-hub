import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { makeRetainedRootContextMessage } from '../src/host/retained-context.js';
import { completePeers, fixture, at } from './specialist-fixture.js';
import { specialistRootFields } from '../src/host/specialist-root-context.js';
import type { SynthesisReviewContext } from '../src/final-review-gate.js';
beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(at + 100000));
afterEach(() => vi.restoreAllMocks());
const decode = (message: {
    content: unknown[];
}) => JSON.parse((message.content[1] as {
    text: string;
}).text);
function context(f: ReturnType<typeof fixture>): SynthesisReviewContext {
    return { binding: f.binding, request: f.req, events: f.root, admittedEvidence: [], specialists: { template: f.template } };
}
it('preserves both exact frozen bodies in the Root protected projection after original prompt loss', () => {
    const f = fixture(), body = decode(makeRetainedRootContextMessage(context(f), 'c'.repeat(64)));
    expect(body.specialist_frozen_originals).toEqual(f.template.originals);
    expect(body.schema_version).toBe('decision-hub-protected-context.v7');
    for (const original of f.template.originals)
        expect(body.specialist_frozen_originals.some((row: {
            body_json: string;
        }) => row.body_json === original.body_json)).toBe(true);
});
it('keeps only the two roles by two completed stages, with separate original source generations', async () => {
    const f = await completePeers(), sources = f.qualify(await f.source()), ctx = { ...context(f), specialists: { template: f.template, sources } };
    const body = decode(makeRetainedRootContextMessage(ctx, 'c'.repeat(64)));
    expect(body.specialist_completed_outputs).toHaveLength(4);
    expect(body.specialist_native_prefixes).toHaveLength(2);
    expect(JSON.stringify(body.specialist_completed_outputs)).toContain('complete original first report positioning');
    expect(body.specialist_completed_outputs.every((row: {
        source_generation: number;
    }) => row.source_generation === 1)).toBe(true);
    expect(body.specialist_role_bindings.every((row: {
        first_pass: {
            delivery_verified: boolean;
        };
    }) => row.first_pass.delivery_verified)).toBe(true);
});
it('leaves genuine legacy contexts at their original version and fields', () => {
    const f = fixture(), ctx = context(f);
    delete (ctx as {
        specialists?: unknown;
    }).specialists;
    const body = decode(makeRetainedRootContextMessage(ctx, 'c'.repeat(64)));
    expect(body.schema_version).toBe('decision-hub-protected-context.v5');
    expect(body).not.toHaveProperty('specialist_frozen_originals');
    expect(body).not.toHaveProperty('specialist_completed_outputs');
});
it('does not accept a typed lookalike template as an authenticated producer projection', () => {
    const f = fixture(), ctx = context(f);
    expect(() => specialistRootFields({ ...ctx, specialists: { template: structuredClone(f.template) } })).toThrow();
});
