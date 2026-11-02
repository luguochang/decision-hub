import { createHash } from 'node:crypto'

const invalid = (): never => { throw new Error('decision_hub_optional_original_canonical_invalid') }

/** Raw UTF-8 bytes are the original. Never hash a reserialized parsed body. */
export const optionalOriginalTextHash = (raw: string): string =>
  createHash('sha256').update(raw, 'utf8').digest('hex')

function codePointOrder(left: string, right: string): number {
  const a = [...left], b = [...right]
  for (let index = 0; index < Math.min(a.length, b.length); index++) {
    const difference = a[index]!.codePointAt(0)! - b[index]!.codePointAt(0)!
    if (difference) return difference
  }
  return a.length - b.length
}

function pythonFloat(value: number): string {
  if (!Number.isFinite(value)) return invalid()
  if (value === 0) return Object.is(value, -0) ? '-0.0' : '0.0'
  const sign = value < 0 ? '-' : ''
  const [mantissa, exponent = '0'] = Math.abs(value).toString().split('e')
  const parts = mantissa!.split('.')
  const whole = parts[0]!, joined = whole + (parts[1] ?? '')
  const first = joined.search(/[1-9]/)
  const digits = joined.slice(first).replace(/0+$/, '')
  const power = Number(exponent) + whole.length - first - 1
  if (power < -4 || power >= 16) {
    const coefficient = digits[0]! + (digits.length > 1 ? '.' + digits.slice(1) : '')
    return sign + coefficient + 'e' + (power < 0 ? '-' : '+') + String(Math.abs(power)).padStart(2, '0')
  }
  if (power < 0) return sign + '0.' + '0'.repeat(-power - 1) + digits
  if (power + 1 >= digits.length) return sign + digits + '0'.repeat(power + 1 - digits.length) + '.0'
  return sign + digits.slice(0, power + 1) + '.' + digits.slice(power + 1)
}

class CanonicalReader {
  private at = 0
  constructor(private readonly raw: string) {}

  read(): unknown {
    this.value()
    if (this.at !== this.raw.length) return invalid()
    return JSON.parse(this.raw) as unknown
  }
  private quoted(): string {
    const start = this.at++
    while (this.at < this.raw.length) {
      const char = this.raw[this.at++]
      if (char === '\\') { this.at++; continue }
      if (char !== '"') continue
      const text = this.raw.slice(start, this.at)
      const value: unknown = JSON.parse(text)
      if (typeof value !== 'string' || /[\uD800-\uDFFF]/u.test(value) || JSON.stringify(value) !== text) return invalid()
      return value
    }
    return invalid()
  }
  private number(): void {
    const token = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/.exec(this.raw.slice(this.at))?.[0]
    if (!token) return invalid()
    const value = Number(token)
    if (/[.eE]/.test(token)) {
      if (!Number.isFinite(value)) return invalid()
      if (pythonFloat(value) !== token) return invalid()
    } else {
      if (token === '-0') return invalid()
      if (!Number.isSafeInteger(value)) throw new Error('decision_hub_optional_original_integer_unsupported')
    }
    this.at += token.length
  }
  private object(): void {
    this.at++
    if (this.raw[this.at] === '}') { this.at++; return }
    let previous: string | undefined
    while (this.at < this.raw.length) {
      if (this.raw[this.at] !== '"') return invalid()
      const key = this.quoted()
      if (previous !== undefined && codePointOrder(previous, key) >= 0) return invalid()
      previous = key
      if (this.raw[this.at++] !== ':') return invalid()
      this.value()
      const delimiter = this.raw[this.at++]
      if (delimiter === '}') return
      if (delimiter !== ',') return invalid()
    }
    return invalid()
  }
  private array(): void {
    this.at++
    if (this.raw[this.at] === ']') { this.at++; return }
    while (this.at < this.raw.length) {
      this.value()
      const delimiter = this.raw[this.at++]
      if (delimiter === ']') return
      if (delimiter !== ',') return invalid()
    }
    return invalid()
  }
  private value(): void {
    const char = this.raw[this.at]
    if (char === '"') { this.quoted(); return }
    if (char === '{') return this.object()
    if (char === '[') return this.array()
    for (const literal of ['true', 'false', 'null']) {
      if (this.raw.startsWith(literal, this.at)) { this.at += literal.length; return }
    }
    return this.number()
  }
}

/** Producer syntax with safe integer tokens. Float tokens retain original IEEE64 values.
 * Parsed output is for wrapper metadata, never arithmetic or rehashing originals. */
export function parseCanonicalOptionalOriginal(raw: string): unknown {
  if (typeof raw !== 'string' || !raw.length || Buffer.byteLength(raw, 'utf8') > 640_000) return invalid()
  return new CanonicalReader(raw).read()
}
