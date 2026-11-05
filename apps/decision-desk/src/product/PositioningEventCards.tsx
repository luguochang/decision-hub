import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { settingsApi } from '../api/decisionSettings'
import { positioningEventsApi, type PositioningEvent, type PositioningEvents } from '../api/positioningEvents'
import { signalPercent } from './PositioningSummary'

const time = (value: string) => new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
const names = { above: '高于预期', in_line: '符合预期', below: '低于预期' }
const phases: Record<string, string> = { announcement: '利率决议', press_conference: '新闻发布会', borrowing_estimate: '借款预估', refunding: '再融资公告', earnings_call: '财报电话会', rule_derived_expiry: '季度到期（按官网规则推导）' }
const states = { not_due: '尚未进入公布前72小时', released: '日程阶段时间已过（结果状态未核验）', volatility_only: '仅提供波动与保护指引', scenario_estimate: '历史情景频率，尚未校准', calendar_only: '日期已确认，具体时刻未定', window_open: '持续观察，进度未核验' }
Object.assign(phases, { voting: '投票日', poll_close: '辖区关票', count_reporting: '计票、非正式结果与认证观察', earnings_release: '业绩公开（约数时刻）', written_commentary: '业绩书面评论', policy_meeting: '货币政策会议日期（决议时刻未知）' })
Object.assign(phases, { official_release_date: '官方发布日', preliminary: '初值', final: '终值' })
Object.assign(phases, { release: '发布', economic_projections: '经济预测摘要（含点阵图）', minutes: '会议纪要', summary_of_opinions: '意见摘要', outlook_full_text: '完整经济展望' })
const phaseLabel = (e: PositioningEvent) => e.phase === 'earnings_release' && e.timing_detail?.kind !== 'approximate_local_time'
  ? '业绩公开' : e.phase ? phases[e.phase] ?? e.phase : ''
const eventTime = (e: PositioningEvent) => {
  if (e.time_precision === 'date') {
    const dates = `${e.scheduled_date}${e.scheduled_end_date ? `至${e.scheduled_end_date}` : ''}`
    const place = e.source_timezone === 'America/Los_Angeles' ? '美国太平洋' : e.source_timezone === 'Asia/Tokyo' ? '日本' : e.source_timezone
    if (e.timing_detail?.kind === 'approximate_local_time') return `${dates} ${place}当地约${e.timing_detail.local_time}，精确公布时刻未知`
    if (e.timing_detail?.kind === 'after_stage') return `${dates} ${place}当地日期；官方仅称紧接业绩公开，没有独立公布时刻`
    return `${dates}（${e.source_timezone ? `${e.source_timezone === 'Asia/Tokyo' ? '日本' : e.source_timezone}当地日期，具体时刻未定` : e.family === 'us_federal_election' ? '美国各地当地日期，无统一北京时间' : '官方日期；来源时区与精确发布时间尚未核实'}）`
  }
  if (e.time_precision === 'window') return `观察下界：${e.window_start_at ? time(e.window_start_at) : '未知'}（北京时间）；${e.window_end_at ? `观察结束：${time(e.window_end_at)}（北京时间）` : '结束未知'}，不代表结果精确发布时间`
  return e.scheduled_at ? `${time(e.scheduled_at)}（北京时间）` : '时刻未知'
}
const sortTime = (e: PositioningEvent) => e.scheduled_at ?? e.window_start_at ?? e.scheduled_date ?? ''
const pct = (value: number) => `${(value * 100).toFixed(1)}%`
const marketStates: Record<string, string> = { A: '多头拥挤', B: '空头拥挤', C: '去杠杆条件已满足', D: '波动压缩', none: '已观测条件未触发', unknown: '状态未知' }
const contextGap = (gap: string) => gap.includes('funding_okx:reference_90d_incomplete') ? 'OKX 90天资金费参考不足'
  : gap.includes('liquidation_confirmation') ? '同期清算确认未知' : gap

function EventMarketContext({ event }: { event: PositioningEvent }) {
  const context = event.market_context
  return <section data-event-market-context aria-label="当前BTC市场监测背景">
    <h4>当前BTC市场监测（非事件冻结预测）</h4>
    {context?.feature_semantics === 'positioning-live-full.v2'
      ? <p>双源实时持仓背景：{marketStates[context.state ?? 'unknown']}。这是查询时的风险观测，方向与操作优势保持未知。</p>
      : <p className="product-muted">旧单源监测背景；未保存完整双源状态。</p>}
    <p>{context?.status === 'available' ? '当前背景有已保存观测。' : context?.status === 'stale' ? '监测背景已陈旧，当前状态未知；下方保留最近保存值。' : '当前监测背景未知。'}</p>
    <p>{context ? '当前DVOL' : '旧版DVOL（时点未知）'}：{(context ? context.dvol : event.dvol) ?? '未知'}；多头拥挤度分位：{signalPercent(context?.crowding.long)}；空头拥挤度分位：{signalPercent(context?.crowding.short)}。</p>
    <p>监测时间：{context?.as_of ? <time dateTime={context.as_of}>{time(context.as_of)}</time> : '未知'}。此处是查看时可用的市场背景，不能证明事件事前已使用这些数据。</p>
    {!context && <p className="product-muted">旧响应未保存分侧拥挤度；旧版综合拥挤度：{event.crowding ?? '未知'}。</p>}
    {context?.source_url && <a href={context.source_url} target="_blank" rel="noreferrer">当前监测来源</a>}
    {Boolean(context?.gaps.length) && <details><summary>当前背景数据缺口（{context!.gaps.length}项）</summary><ul>{context!.gaps.map((gap, index) => <li key={`${index}:${gap}`}>{contextGap(gap)}</li>)}</ul></details>}
  </section>
}

function EventCard({ event: e }: { event: PositioningEvent }) {
  return <article className="product-card" aria-label={e.title}>
    <h3>{e.title}{e.phase && ` · ${phaseLabel(e)}`}</h3>
    <p>{eventTime(e)} · {states[e.card_state]}{e.jurisdiction && ` · 辖区 ${e.jurisdiction}`}</p>
    {e.gaps.includes('planned_statement_rule_derived') && <p className="product-muted">按常规会议声明发布时间规则推导的计划；实际公布时间与结果尚未核验。</p>}
    {e.gaps.includes('planned_release_rule_derived') && <p className="product-muted">按官方公开规则推导的发布计划；实际公布时间与结果尚未核验。</p>}
    {e.time_precision === 'date' && !e.source_timezone && Boolean(e.jurisdiction?.trim()) && <p className="product-muted">{e.family === 'us_federal_election' ? '按保守日期范围保留，不代表投票或结果阶段仍在进行。' : '按保守日期范围保留，不代表事件阶段仍在进行。'}</p>}
    <p>目录优先级 {e.requested_grade}；实测等级 {e.grade ?? '未知'}。{e.volatility_context.sample_count} 个可用历史样本。</p>
    <p>市场一致预期：{e.consensus_status === 'expected_unknown' ? '预期未知' : String(e.consensus_value)}。{e.consensus_status === 'expected_unknown' && '当前不给出方向概率。'}{e.consensus_source_url && <a href={e.consensus_source_url} target="_blank" rel="noreferrer">公开预期来源</a>}{e.consensus_known_at && `（材料截至${time(e.consensus_known_at)}）`}</p>
    <p>历史波动相对同时段：{e.volatility_context.measured_vol_ratio === null ? '尚无足够数据' : `${e.volatility_context.measured_vol_ratio.toFixed(2)} 倍`}。</p>
    <EventMarketContext event={e} />
    {e.card_state !== 'not_due' && <><ul>{e.scenarios.map(s => <li key={s.scenario}><strong>{names[s.scenario]}</strong>：{s.probabilities ? `BTC 4h 上涨 ${pct(s.probabilities.up)} / 中性 ${pct(s.probabilities.neutral)} / 下跌 ${pct(s.probabilities.down)}` : '样本不足，方向未知'}；{s.action}</li>)}</ul><p>{e.protective_guidance}</p></>}
    <a href={e.source_url} target="_blank" rel="noreferrer">官方日程来源</a>
    {e.gaps.length > 0 && <><p className="product-muted">本事件有{e.gaps.length}项数据或预测缺口{e.gaps.some(gap => /failed|error|rejected/.test(gap)) ? '，包含失败记录' : ''}。</p><details><summary>事件缺口与失败原码</summary><ul>{e.gaps.map((gap, index) => <li key={`${index}:${gap}`}>{gap}</li>)}</ul></details></>}
  </article>
}

const signedOwner = () => { try { return settingsApi.session()?.owner_id ?? null } catch { return null } }
function upcoming(event: PositioningEvent, asOf: string) {
  if (event.time_precision === 'window') return !event.window_end_at || new Date(event.window_end_at) >= new Date(asOf)
  if (event.time_precision === 'date') {
    if (!event.source_timezone && event.jurisdiction?.trim()) {
      // Match conservative backend visibility without guessing a source timezone.
      const visibleEnd = Date.parse(`${event.scheduled_end_date ?? event.scheduled_date}T00:00:00Z`) + 2 * 86_400_000
      return visibleEnd >= Date.parse(asOf)
    }
    const parts = new Intl.DateTimeFormat('en', { timeZone: event.source_timezone ?? 'UTC', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(asOf))
    const day = ['year', 'month', 'day'].map(type => parts.find(part => part.type === type)?.value).join('-')
    return (event.scheduled_end_date ?? event.scheduled_date ?? '') >= day
  }
  return Boolean(event.scheduled_at && new Date(event.scheduled_at) >= new Date(asOf))
}
const sourceRequirement = (reason: string) => reason.startsWith('coverage_source_requirement_')
const coverageReason = (reason: string) => /^coverage_source_requirement_unresolved:official-stage-unverified:fomc:\d{4}-\d{2}-\d{2}:announcement$/.test(reason)
  ? 'FOMC利率决议、声明或公告阶段尚未独立确认；会议日期或新闻发布会不能证明该阶段。'
  : sourceRequirement(reason) ? '来源事项尚未确认' : reason
const reviewDomains = new Map<string, string>([['macro_monetary', '宏观与货币政策'], ['fiscal', '财政与国债融资'], ['major_earnings', '重要公司财报'], ['crypto_structure', '加密市场结构']])
const coverageFamilyTitle = (key: string, catalog: PositioningEvents['catalog']) => catalog
  .find(item => key.startsWith(`${item.family}:`))?.title.trim() || '其他待核对事项'

function coverageItemSummary(values: string[], label: (value: string) => string, empty = '无已确认缺项') {
  if (values.length === 0) return empty
  const counts = new Map<string, number>()
  values.forEach(value => { const title = label(value); counts.set(title, (counts.get(title) ?? 0) + 1) })
  return `${values.length}项（${[...counts].map(([title, count]) => `${title}${count}项`).join('、')}）`
}

function CoverageRawDetails({ title, values }: { title: string; values: string[] }) {
  return values.length > 0 && <details><summary>{title}</summary><ul>{values.map((value, index) => <li key={`${index}:${value}`}>{value}</li>)}</ul></details>
}

function IndependentEventCoverage({ audit, catalog }: { audit: PositioningEvents['coverage_audit']; catalog: PositioningEvents['catalog'] }) {
  const sourceReasons = audit?.reasons.filter(sourceRequirement) ?? []
  return <section data-independent-event-coverage aria-label="独立重大事件覆盖检查" role="status">
    <strong>独立重大事件覆盖：{audit?.status === 'verified' ? '已核对清单范围（不保证穷尽突发事件）' : '尚未完成'}</strong>
    {!audit && <p>独立必查清单不可用，目录内覆盖不能证明重大事件完整。</p>}
    {audit && <><p>日程缺失或日期、阶段核对不一致：{coverageItemSummary(audit.missing_event_keys, key => coverageFamilyTitle(key, catalog))}；未登记事件族：{audit.unregistered_families.join('、') || '无已确认缺项'}。</p><p>未检查或已过期来源：{coverageItemSummary(audit.unreviewed_or_stale_sources, domain => reviewDomains.get(domain) ?? '其他待核对来源', '无')}；检查限制：{audit.reasons.map(coverageReason).join('、') || '仅覆盖已核对清单范围'}。</p>
      <CoverageRawDetails title="日程核对缺口原码" values={audit.missing_event_keys} />
      <CoverageRawDetails title="来源域核对原码" values={audit.unreviewed_or_stale_sources} /></>}
    {sourceReasons.length > 0 && <><p>{sourceReasons.length}条来源核验提示。</p><CoverageRawDetails title="来源核对缺口原码" values={sourceReasons} /></>}
  </section>
}
export function PositioningEventCards({ scope = 'all', search = '', family = 'all', onFamilyChange }: { scope?: 'all' | 'upcoming' | 'history'; search?: string; family?: string; onFamilyChange?: (family: string) => void }) {
  const [session, setSession] = useState(() => ({ owner: signedOwner(), epoch: 0 }))
  useEffect(() => {
    const changed = () => setSession(previous => ({ owner: signedOwner(), epoch: previous.epoch + 1 }))
    const unavailable = () => setSession(previous => ({ owner: null, epoch: previous.epoch + 1 }))
    window.addEventListener('decision-hub-settings-session-changed', changed)
    window.addEventListener('decision-hub-settings-session-unavailable', unavailable)
    setSession(previous => previous.owner === signedOwner() ? previous : { owner: signedOwner(), epoch: previous.epoch + 1 })
    return () => { window.removeEventListener('decision-hub-settings-session-changed', changed); window.removeEventListener('decision-hub-settings-session-unavailable', unavailable) }
  }, [])
  const owner = signedOwner() === session.owner ? session.owner : null
  const query = useQuery({ queryKey: ['positioning-events', owner, session.epoch], queryFn: ({ signal }) => positioningEventsApi.read(signal), enabled: Boolean(owner), retry: false, refetchInterval: 60_000 })
  const events = [...(owner ? query.data?.events ?? [] : [])].filter(event => (family === 'all' || event.family === family)
    && `${event.title} ${event.family} ${event.phase ?? ''} ${event.jurisdiction ?? ''}`.toLowerCase().includes(search.trim().toLowerCase())
    && (scope === 'all' || upcoming(event, query.data!.as_of) === (scope === 'upcoming'))).sort((a, b) => sortTime(a).localeCompare(sortTime(b)))
  const catalog = owner ? query.data?.catalog ?? [] : []
  const unknownFamily = family !== 'all' && !catalog.some(item => item.family === family)
  const active = events.filter(event => event.card_state === 'volatility_only' || event.card_state === 'scenario_estimate')
  const calendar = events.filter(event => event.card_state === 'calendar_only' || event.card_state === 'window_open')
  const future = events.filter(event => event.card_state === 'not_due')
  const released = events.filter(event => event.card_state === 'released')
  const gaps = events.filter(event => event.gaps.length > 0)
  return <section aria-label="多事件事前卡片">
    <h2>重要事件日程与事前预案</h2>
    {onFamilyChange && <div className="design-filter-row">
      <label>重要日程类别<select aria-label="重要日程类别" value={family} disabled={!owner || query.isError || catalog.length === 0} onChange={change => onFamilyChange(change.target.value)}>
        <option value="all">全部重要日程类别</option>
        {unknownFamily && <option value={family} disabled>{family}（目录待核对）</option>}
        {catalog.map(item => <option key={item.family} value={item.family}>{item.title}</option>)}
      </select></label>
      <span className="small">{!owner ? '查看身份尚未就绪，类别暂不可选。' : query.isError ? '重要日程目录读取失败，类别暂不可选。' : query.isLoading ? '正在读取重要日程目录…' : catalog.length === 0 ? '重要日程目录暂无可核对类别。' : unknownFamily ? '当前类别尚未在已读目录中核对，请选择已登记类别。' : '仅筛选重要日程，不改变原宏观账本类别。'}</span>
    </div>}
    {!owner && <p role="status">等待已配对的查看身份就绪，再读取重要事件日程。</p>}
    {query.isLoading && <p role="status">正在核对事件日程…</p>}
    {query.isError && <p role="alert">事件材料暂时无法读取，请核对登录与来源材料。</p>}
    {owner && query.data && <>
      <p className="product-muted">精确日程在公布前72小时展示预案；日期已确认但时刻未知的事件单列。保留最近7天记录及结束未知的观察窗口。缺少适配样本与模型时方向概率未知。</p>
      {query.data.events.length === 0 && <p>暂无可核对的官方日程。</p>}
      <IndependentEventCoverage audit={query.data.coverage_audit} catalog={catalog} />
      <p data-event-coverage-summary>共{events.length}项官方日程：72小时内{active.length}项，日期或持续观察{calendar.length}项，远期{future.length}项，最近已发生{released.length}项。{gaps.length > 0 && <strong>{gaps.length}项事件存在数据或预测缺口，展开对应日程可核对全部记录。</strong>}</p>
      <section data-event-window="72h" aria-label="72小时内重要事件"><h3>72小时内需关注（{active.length}项）</h3>
        {active.length ? active.map(event => <EventCard key={event.event_key} event={event} />) : <p className="product-muted">当前没有进入72小时窗口的预案；远期日程仍可在下方查看。</p>}</section>
      {calendar.length > 0 && <section data-event-window="calendar" aria-label="日期与持续观察窗口"><h3>日期与持续观察窗口（{calendar.length}项）</h3>{calendar.map(event => <EventCard key={event.event_key} event={event} />)}</section>}
      {future.length > 0 && <details data-event-window="future"><summary>远期官方日程（{future.length}项，尚未进入72小时窗口）</summary>
        <p className="product-muted">保留全部远期日程和缺口；进入72小时窗口后自动移至上方展开区域。</p>{future.map(event => <EventCard key={event.event_key} event={event} />)}</details>}
      {released.length > 0 && <details data-event-window="released"><summary>最近已发生日程（{released.length}项；结果未核验）</summary>{released.map(event => <EventCard key={event.event_key} event={event} />)}</details>}
      {query.data.uncovered_families.length > 0 && <details><summary>日程覆盖缺口（{query.data.uncovered_families.length} 类）</summary><ul>{query.data.uncovered_families.map(family => <li key={family}>{query.data!.catalog.find(c => c.family === family)?.title ?? family}：未来官方日程尚未取得。</li>)}</ul></details>}
    </>}
  </section>
}
