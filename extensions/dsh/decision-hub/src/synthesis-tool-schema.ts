import { z } from 'zod'
import type { ParameterSchemaSpec, ValueSchemaSpec } from '@deepseek-ai/dsh-tools'
import { researchSynthesisCandidateSchema } from '@decision-hub/contracts-ts'

/** Project field names and types from the actual generated contract into DSH's
 * model-visible schema. Zod remains authoritative for ranges, dates, unique
 * lists, and the complete contract; this projection never repairs a claim. */
function project(schema: z.ZodTypeAny): ValueSchemaSpec {
  if (schema instanceof z.ZodEffects) return project(schema.innerType())
  if (schema instanceof z.ZodOptional) return project(schema.unwrap())
  if (schema instanceof z.ZodObject) {
    if (schema._def.unknownKeys !== 'strict') throw new Error('synthesis_schema_projection_open_object')
    const properties: ParameterSchemaSpec = {}
    for (const [name, field] of Object.entries(schema.shape) as [string, z.ZodTypeAny][]) {
      properties[name] = { ...project(field), ...(!field.isOptional() ? { required: true as const } : {}) }
    }
    return { type: 'object', properties, additionalProperties: false }
  }
  if (schema instanceof z.ZodArray) {
    const bounds = [schema._def.minLength && `Minimum items: ${schema._def.minLength.value}.`,
      schema._def.maxLength && `Maximum items: ${schema._def.maxLength.value}.`].filter(Boolean).join(' ')
    return { type: 'array', items: project(schema.element), ...(bounds ? { description: bounds } : {}) }
  }
  if (schema instanceof z.ZodUnion) {
    const branches = schema.options.map(project) as [ValueSchemaSpec, ValueSchemaSpec, ...ValueSchemaSpec[]]
    return { oneOf: branches }
  }
  if (schema instanceof z.ZodEnum) return { type: 'string', enum: schema.options }
  if (schema instanceof z.ZodLiteral && typeof schema.value === 'string') return { type: 'string', const: schema.value }
  if (schema instanceof z.ZodNull) return { type: 'null' }
  if (schema instanceof z.ZodString) {
    const checks = schema._def.checks.map(check => check.kind === 'min' ? `Minimum length: ${check.value}.`
      : check.kind === 'datetime' ? 'RFC3339 datetime with timezone required.' : '').filter(Boolean).join(' ')
    return { type: 'string', ...(checks ? { description: checks } : {}) }
  }
  if (schema instanceof z.ZodNumber) {
    const checks = schema._def.checks.map(check => check.kind === 'min' ? `Minimum: ${check.value}.`
      : check.kind === 'max' ? `Maximum: ${check.value}.` : '').filter(Boolean).join(' ')
    return { type: 'number', ...(checks ? { description: checks } : {}) }
  }
  throw new Error(`synthesis_schema_projection_unsupported:${schema._def.typeName}`)
}

export const synthesisCandidateToolSchema = project(researchSynthesisCandidateSchema)
