/** 只格式化已核验的十进制原文；金额从不经过浮点 Number。 */
export function reportDecimal(raw: string, places: 2 | 6 = 2): string {
  const match = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(raw)
  if (!match) return raw
  const fraction = match[3] ?? match[4] ?? ''
  const digits = ((match[2] ?? '0') + fraction).replace(/^0+/, '') || '0'
  const shift = BigInt(match[5] ?? '0') - BigInt(fraction.length) + BigInt(places)
  let rounded = '0'
  if (digits !== '0' && shift >= 0n) {
    // 极端指数保留原文，不为显示分配任意长度字符串。
    if (shift > 10000n) return raw
    rounded = digits + '0'.repeat(Number(shift))
  } else if (digits !== '0') {
    const removed = -shift
    if (removed > BigInt(digits.length)) return raw
    const split = digits.length - Number(removed), tail = digits.slice(split)
    const retained = BigInt(digits.slice(0, split) || '0')
    const aboveHalf = tail[0] > '5' || (tail[0] === '5' && /[1-9]/.test(tail.slice(1)))
    const oddTie = tail[0] === '5' && !/[1-9]/.test(tail.slice(1)) && retained % 2n === 1n
    rounded = (retained + (aboveHalf || oddTie ? 1n : 0n)).toString()
    if (rounded === '0') return raw
  }
  const fixed = rounded.padStart(places + 1, '0')
  const whole = fixed.slice(0, -places).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${match[1] === '-' ? '-' : ''}${whole}.${fixed.slice(-places)}`
}
