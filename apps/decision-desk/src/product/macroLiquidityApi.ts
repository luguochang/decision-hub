import { z } from 'zod'
import { requestResponse } from '../api/client'
import { settingsApi } from '../api/decisionSettings'

const decimal = z.string().regex(/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/)
  .refine(value => Number.isFinite(Number(value)), '数值必须有限')
const metricSchema = z.object({ id: z.string().min(1), label: z.string().min(1), value: decimal.nullable(), unit: z.string(),
  observation_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).nullable(), available_at: z.string().datetime({ offset: true }).nullable(),
  percentile_1y: decimal.refine(value => Number(value) >= 0 && Number(value) <= 1, '分位须在0至1之间').nullable(),
  weekly_change: decimal.nullable(), four_week_change: decimal.nullable(),
}).strict()
const schema = z.object({ schema_version: z.literal('macro-liquidity.v1'), owner_id: z.string().min(1),
  as_of: z.string().datetime({ offset: true }), timing_basis: z.literal('configured_release_schedule'),
  vintage_status: z.literal('current_visible_not_historical_vintage'), gaps: z.record(z.string()),
  metrics: z.array(metricSchema).refine(rows => new Set(rows.map(row => row.id)).size === rows.length, '指标不可重复'),
}).strict()
export type MacroLiquiditySnapshot = z.infer<typeof schema>
export const macroLiquidityApi = {
  read: async (asOf?: string, signal?: AbortSignal): Promise<MacroLiquiditySnapshot> => {
    const owner = settingsApi.session()?.owner_id
    if (!owner) throw new Error('decision_settings_session_required')
    const query = asOf ? `?${new URLSearchParams({ as_of: asOf })}` : ''
    const row = schema.parse(await requestResponse(`/v1/decision-settings/research/macro-liquidity${query}`,
      response => response.json(), { credentials: 'include', signal }))
    if (row.owner_id !== owner || settingsApi.session()?.owner_id !== owner) throw new Error('macro_liquidity_owner_changed')
    return row
  },
}
