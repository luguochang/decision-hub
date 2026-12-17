import type { Context } from '@deepseek-ai/cordis'
import {
  researchSynthesisCandidateSchema,
  type ResearchSynthesisCandidate,
} from '@decision-hub/contracts-ts'
import { defineTool, parameterSchemaSpecToJsonSchema, type ToolDefinition } from '@deepseek-ai/dsh-tools'
import {
  evaluateFinalReviewGate, readSynthesisReviewContext, normalizeSynthesisCandidate,
  type FinalReviewGateMetadata, type SynthesisReviewContextReader,
} from './final-review-gate.js'
import { verifySynthesisProviderInput } from './host/provider-input.js'
import { synthesisCandidateToolSchema } from './synthesis-tool-schema.js'

export const name = 'decision-hub-synthesis-tool'
export const inject = ['tools']
export const SYNTHESIS_TOOL_NAME = 'decision_hub_synthesis_submit'

export { normalizeSynthesisCandidate } from './final-review-gate.js'

const parameters = {
  candidate: {
    ...synthesisCandidateToolSchema,
    required: true,
    description: (
      'The complete research-synthesis-candidate.v1 object. It must use the exact '
      + 'request_id and Evidence IDs from the canonical request and successful research results. '
      + 'Follow every nested field in this schema. horizons is a top-level sibling of causal_case. '
      + 'Every causal link requires both confirmation and invalidation. Put a mechanism explanation '
      + 'inside statement; do not replace the required fields with new keys. Lists of IDs must be unique. '
      + 'The canonical validator additionally enforces non-empty strings, probability bounds, list bounds '
      + 'and timezone-aware datetimes. Missing facts remain missing; do not invent evidence or calibrated probabilities.'
    ),
  },
} as const

/**
 * Capture synthesis through DSH's validated Tool boundary.
 *
 * The Zod validator is generated from the canonical YAML contract. Returning
 * the validated object as structured Tool output lets the Hub attest it from
 * the DSH trajectory even when the model adds prose to its final message.
 */
export interface SynthesisToolConfig {
  readonly reviewContext?: SynthesisReviewContextReader
  readonly providerInput?: (context: Awaited<ReturnType<SynthesisReviewContextReader>>, executionSessionId: string,
    callId: string, actualArguments: unknown, signal: AbortSignal) => Promise<unknown>
}
export type SynthesisToolResult = {
  readonly schema_version: 'decision-hub-synthesis-tool-result.v1'
  readonly candidate: ResearchSynthesisCandidate
  readonly review_gate: FinalReviewGateMetadata
}

export function createSynthesisToolDefinition(config: SynthesisToolConfig = {}): ToolDefinition {
  const definition = defineTool({
    name: SYNTHESIS_TOOL_NAME,
    description: (
      'Freeze the complete final Decision Hub research synthesis after all '
      + 'approved evidence work is complete. A final-review-required error freezes this exact candidate; use the single budgeted reviewer, then resubmit unchanged. Invalid schema must be corrected '
      + 'inside this DSH session; this Tool does not fetch data, publish, notify, or trade.'
    ),
    // Preserve the original raw arguments for provider attestation and the
    // existing representation-only normalizer. The visible nested contract
    // guides new calls; strict Zod validation still checks the normalized value.
    parameters: { candidate: { type: 'json', required: true } } as const,
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
    },
    async execute(args, exec): Promise<ResearchSynthesisCandidate | SynthesisToolResult> {
      if (exec.agent === undefined) throw new Error('decision_hub_synthesis_agent_required')
      const candidate = researchSynthesisCandidateSchema.parse(normalizeSynthesisCandidate(args.candidate))
      // The unconfigured factory retains the legacy shape boundary. The live
      // plugin always installs the official Host reader and cannot bypass it.
      if (config.reviewContext === undefined) return candidate
      const context = await config.reviewContext(exec.agent, candidate.request_id, exec.signal)
      exec.signal.throwIfAborted()
      if (config.providerInput) {
        await config.providerInput(context, exec.agent.id, exec.callId, args, exec.signal)
        exec.signal.throwIfAborted()
      }
      const reviewGate = evaluateFinalReviewGate(context, candidate, exec.callId, normalizeSynthesisCandidate)
      return { schema_version: 'decision-hub-synthesis-tool-result.v1', candidate, review_gate: reviewGate }
    },
  })
  return { ...definition, parameters: { ...parameterSchemaSpecToJsonSchema(parameters) } }
}

export function apply(ctx: Context): void {
  ctx.tools.register(createSynthesisToolDefinition({
    reviewContext: (agent, requestId, signal) => readSynthesisReviewContext(ctx.root, agent, requestId, signal),
    providerInput: (context, sessionId, callId, args, signal) => verifySynthesisProviderInput(ctx.root, context, sessionId, callId, args, signal),
  }))
}
