import { z } from 'zod'
import { requestResponse } from './client'
import { settingsApi } from './decisionSettings'
import { positioningCrowdingSchema, positioningFullObservationSchema, positioningProbabilitiesSchema, positioningTailSchema } from './perpetualForecastBasis'

const date = z.string().datetime({ offset: true })
const decimal = z.string().refine(value => value.trim() !== '' && Number.isFinite(Number(value)), '指标须为有限数值')
const sourceError = z.enum(['provider_timeout', 'provider_rate_limited', 'provider_upstream_unavailable',
  'provider_request_rejected', 'provider_transport_unavailable', 'provider_output_invalid'])
const alert = z.object({ rule_id: z.string(), state: z.string(), observed_at: date, message: z.string() }).strict()
const observationAlert = alert.extend({ alarm_kind: z.literal('positioning_observation'), observation_message: z.string(),
  protection: z.object({ status: z.literal('not_qualified'), message: z.null(), qualification_ref: z.null(),
    reason: z.literal('positioning_full_state_protection_not_qualified') }).strict() }).strict()
const instrument = z.object({ instrument_id: z.string(), symbol: z.enum(['BTCUSDT', 'ETHUSDT']), as_of: date.nullable(),
  status: z.string(), model_version: z.string().nullable(), probabilities: positioningProbabilitiesSchema.nullable(),
  reference_probabilities: positioningProbabilitiesSchema.nullable().optional(), tail: positioningTailSchema,
  crowding: positioningCrowdingSchema, state: z.string(), metrics: z.array(z.object({ venue: z.string(), metric: z.string(),
    value: decimal.nullable(), status: z.enum(['ok', 'partial', 'error']), period_end: date.nullable(), fetched_at: date,
    error_code: sourceError.nullable().optional(), raw_sha256: z.string().regex(/^[a-f0-9]{64}$/).nullable().optional(),
    source_url: z.string().url(), coverage: z.record(z.unknown()).nullable().optional() }).strict()),
  alerts: z.array(alert), gaps: z.array(z.string()),
}).strict()
const base = z.object({ owner_id: z.string().min(1), as_of: date,
  model: z.object({ status: z.enum(['qualified', 'not_qualified', 'unavailable']), model_version: z.string().nullable(),
    training_cutoff: date.nullable(), reasons: z.array(z.string()) }).strict(),
})
const fullInstrument = instrument.extend({ feature_semantics: z.literal('binance-research-proxy.v1'),
  live_observation: positioningFullObservationSchema.nullable(), alerts: z.array(z.union([alert, observationAlert])),
}).strict().superRefine((value, context) => {
  const evidence = value.live_observation?.liquidation_confirmation.evidence
  if (evidence && evidence.symbol !== value.symbol) context.addIssue({ code: 'custom', message: '清算原件标的须一致' })
  if (value.live_observation && value.as_of && Date.parse(value.live_observation.as_of) !== Date.parse(value.as_of)) {
    context.addIssue({ code: 'custom', message: '实时观测时点须与监测记录一致' })
  }
})
export const positioningOverviewSchema = z.discriminatedUnion('schema_version', [
  base.extend({ schema_version: z.literal('positioning-overview.v1'), instruments: z.array(instrument) }).strict(),
  base.extend({ schema_version: z.literal('positioning-overview.v2'), instruments: z.array(fullInstrument) }).strict(),
]).refine(value => new Set(value.instruments.map(row => row.symbol)).size === value.instruments.length, '标的不可重复')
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
