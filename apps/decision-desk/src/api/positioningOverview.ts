import { z } from 'zod'
import { requestResponse } from './client'
import { settingsApi } from './decisionSettings'
import { positioningCrowdingSchema, positioningProbabilitiesSchema, positioningTailSchema } from './perpetualForecastBasis'

const date = z.string().datetime({ offset: true })
const decimal = z.string().refine(value => value.trim() !== '' && Number.isFinite(Number(value)), '指标须为有限数值')
export const positioningOverviewSchema = z.object({ schema_version: z.literal('positioning-overview.v1'), owner_id: z.string().min(1), as_of: date,
  model: z.object({ status: z.enum(['qualified', 'not_qualified', 'unavailable']), model_version: z.string().nullable(),
    training_cutoff: date.nullable(), reasons: z.array(z.string()) }).strict(),
  instruments: z.array(z.object({ instrument_id: z.string(), symbol: z.enum(['BTCUSDT', 'ETHUSDT']), as_of: date.nullable(),
    status: z.string(), model_version: z.string().nullable(), probabilities: positioningProbabilitiesSchema.nullable(),
    reference_probabilities: positioningProbabilitiesSchema.nullable().optional(), tail: positioningTailSchema,
    crowding: positioningCrowdingSchema, state: z.string(), metrics: z.array(z.object({ venue: z.string(), metric: z.string(),
      value: decimal.nullable(), status: z.enum(['ok', 'partial', 'error']), period_end: date.nullable(), fetched_at: date,
      source_url: z.string().url(), coverage: z.record(z.unknown()).nullable().optional() }).strict()),
    alerts: z.array(z.object({ rule_id: z.string(), state: z.string(), observed_at: date, message: z.string() }).strict()),
    gaps: z.array(z.string()),
  }).strict()).refine(rows => new Set(rows.map(row => row.symbol)).size === rows.length, '标的不可重复'),
}).strict()
export type PositioningOverview = z.infer<typeof positioningOverviewSchema>
export const positioningOverviewApi = {
  read: async (signal?: AbortSignal): Promise<PositioningOverview> => {
    const owner = settingsApi.session()?.owner_id
    if (!owner) throw new Error('decision_settings_session_required')
    const value = positioningOverviewSchema.parse(await requestResponse('/v1/decision-settings/research/positioning', response => response.json(),
      { credentials: 'include', cache: 'no-store', signal }))
    if (value.owner_id !== owner || settingsApi.session()?.owner_id !== owner) throw new Error('positioning_overview_owner_changed')
    return value
  },
}
