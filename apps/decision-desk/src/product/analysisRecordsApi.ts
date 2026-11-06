import { z } from 'zod'
import { api, requestResponse } from '../api/client'
import type { ResearchRunView } from '../api/types'
import { settingsApi } from '../api/decisionSettings'
import { positioningSchema } from '../api/perpetualForecastBasis'
import { decisionSettingsPartitionV1Schema } from '../../../../packages/contracts_ts/src/generated/r2'
import { queueAnalysisRead, type AnalysisReadOrder } from './analysisReadQueue'
const probabilities = z.array(z.object({ outcome_id: z.enum(['up', 'neutral', 'down']), value: z.string() }).strict()).length(3).nullable()
const resultSchema = z.object({ actual_category: z.enum(['up', 'neutral', 'down']), actual_return_fraction: z.string(),
  multiclass_brier: z.string().nullable(), log_loss: z.object({ status: z.enum(['finite', 'infinite', 'unavailable']),
    value: z.string().nullable(), reason: z.string().nullable() }).optional(),
  base_rate_comparison: z.object({ base_rate_brier: z.string().nullable(), brier_skill: z.string().nullable() }).passthrough().nullable().optional(),
}).passthrough()
const schema = z.object({ owner_id: z.string(), run_id: z.string(), run_status: z.string().optional(),
  read_scope: z.enum(['full', 'metadata_only']).optional(),
  instrument_id: z.string().nullable(), horizon: z.string().nullable(),
  partition: decisionSettingsPartitionV1Schema.nullable().optional(),
  published_at: z.string().datetime({ offset: true }).nullable().optional(),
  forecast_as_of: z.string().datetime({ offset: true }).nullable().optional(),
  forecast_window_start: z.string().datetime({ offset: true }).nullable().optional(),
  forecast_window_end: z.string().datetime({ offset: true }).nullable().optional(),
  publication_status: z.enum(['available', 'unavailable']).nullable().optional(),
  admission_ref: z.object({ ref: z.string(), hash: z.string() }).strict().nullable(), baseline_probabilities: probabilities,
  final_probabilities: probabilities, action: z.object({ action: z.string(), target_side: z.string() }).strict().nullable(),
  positioning: positioningSchema.nullable().optional(),
  reason: z.string().nullable(), valid_until: z.string().datetime({ offset: true }).nullable(), gaps: z.array(z.string()),
  failure_cause: z.object({ code: z.enum(['provider_credits_rejected', 'provider_transport_failed']),
    known_at: z.string().datetime({ offset: true }), source_ref: z.object({
      output_id: z.string().regex(/^model_finish_[a-f0-9]{40}$/),
      payload_hash: z.string().regex(/^[a-f0-9]{64}$/),
    }).strict() }).strict().nullable().optional(),
  error_code: z.string().nullable(), report_error: z.string().nullable(), score_error: z.string().nullable(),
  score: z.object({ status: z.enum(['not_due', 'pending', 'unsupported', 'observed']), result: resultSchema.nullable() }).passthrough().nullable(),
}).strict()
export type AnalysisRecord = z.infer<typeof schema>
export const analysisRecordsApi = {
  runs: async (): Promise<ResearchRunView[]> => {
    const rows: ResearchRunView[] = []
    for (;;) {
      const page = await api.researchRunsPage({ limit: 100, offset: rows.length })
      rows.push(...page.items)
      if (!page.items.length || page.total !== null && rows.length >= page.total) return rows
    }
  },
  read: async (run: string, signal?: AbortSignal, order?: AnalysisReadOrder, scope: 'full' | 'metadata_only' = 'full'): Promise<AnalysisRecord> => {
    const owner = settingsApi.session()?.owner_id
    if (!owner) throw new Error('decision_settings_session_required')
    await Promise.resolve()
    signal?.throwIfAborted()
    const raw = await queueAnalysisRead(run, signal, order, () => {
      if (settingsApi.session()?.owner_id !== owner) throw new Error('perpetual_analysis_owner_changed')
      return requestResponse(`/v1/decision-settings/research/analysis/${encodeURIComponent(run)}${scope === 'metadata_only' ? '?read_scope=metadata_only' : ''}`,
        response => response.json(), { credentials: 'include', signal }, undefined, { timeoutMs: 120_000 })
    })
    const row = schema.parse(raw)
    if (row.owner_id !== owner || settingsApi.session()?.owner_id !== owner) throw new Error('perpetual_analysis_owner_changed')
    if (row.run_id !== run) throw new Error('perpetual_analysis_run_mismatch')
    if (row.read_scope === 'metadata_only') {
      if (scope === 'full') throw new Error('perpetual_analysis_full_scope_required')
      if ([row.final_probabilities, row.action, row.reason, row.valid_until,
        row.score, row.published_at, row.forecast_as_of, row.forecast_window_start,
        row.forecast_window_end, row.publication_status, row.report_error, row.score_error].some(value => value != null)) {
        throw new Error('perpetual_analysis_metadata_scope_invalid')
      }
    }
    return row
  },
}
