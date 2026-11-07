import { z } from 'zod'
import { decisionPositiveDecimalV2Schema, decisionSourceRefV1Schema, decisionUtcTimestampV2Schema } from '../../../../packages/contracts_ts/src/generated/r2'
import { canonicalDecisionBody } from '../api/decisionOriginals'

const text = z.string().refine(value => value.trim().length > 0)
const declaration = z.object({
  schema_version: z.literal('perpetual-protection-declaration.v1'),
  candidate_id: text, instrument_id: text, instrument_ref: decisionSourceRefV1Schema,
  reference: z.object({
    price_type: z.enum(['trade', 'mark', 'index']), evidence_ref: decisionSourceRefV1Schema,
    value: decisionPositiveDecimalV2Schema,
    provider_observed_at: decisionUtcTimestampV2Schema, received_at: decisionUtcTimestampV2Schema,
    declared_max_age_seconds: z.number().int().positive().safe(), age_rationale: text,
  }).strict(),
  stop_loss: decisionPositiveDecimalV2Schema, take_profit: decisionPositiveDecimalV2Schema,
  distances: z.object({
    stop_loss_fraction: decisionPositiveDecimalV2Schema,
    take_profit_fraction: decisionPositiveDecimalV2Schema,
    rationale: text, basis_refs: z.array(decisionSourceRefV1Schema).min(1),
  }).strict(),
  narrative: text,
}).strict()

/** Presentation only: neither source authentication nor protection approval. */
export function formatRecognizedProtectionStatement(statement: string): string {
  if ([...statement].length > 8000) return statement
  try {
    const original: unknown = JSON.parse(statement)
    if (canonicalDecisionBody(original) !== statement) return statement
    const result = declaration.safeParse(original)
    if (!result.success) return statement
    const value = result.data, quote = value.reference, distances = value.distances
    const priceTypes = { trade: '成交价（trade）', mark: '标记价格（mark）', index: '指数价格（index）' }
    return [
      '作者声明，原件与独立审查仍须核对。',
      `候选：${value.candidate_id}；合约：${value.instrument_id}`,
      `合约引用：${value.instrument_ref.ref}（${value.instrument_ref.hash}）`,
      `参考价格类型：${priceTypes[quote.price_type]}`,
      `作者参考价格：${quote.value}`,
      `参考原件引用：${quote.evidence_ref.ref}（${quote.evidence_ref.hash}）`,
      `提供方原始时点：${quote.provider_observed_at}`,
      `本地接收时点：${quote.received_at}`,
      `作者声明的最大年龄：${quote.declared_max_age_seconds} 秒`,
      `年龄理由：${quote.age_rationale}`,
      `止损价：${value.stop_loss}；止盈价：${value.take_profit}`,
      `止损距离比例原值：${distances.stop_loss_fraction}`,
      `止盈距离比例原值：${distances.take_profit_fraction}`,
      `距离理由：${distances.rationale}`,
      `距离依据引用：${distances.basis_refs.map(item => `${item.ref}（${item.hash}）`).join('；')}`,
      `时间退出、失效与适用说明：${value.narrative}`,
    ].join('\n')
  } catch { return statement }
}
