import { parameterSchemaSpecToJsonSchema as q } from "@deepseek-ai/dsh-tools";
import { createHash as I } from "node:crypto";
import { H as z, I as k, J as A, K as L, L as T, M as N, N as $, O as M, P as Z, Q as C, R, F as U, S as l, T as P } from "./baseline-transport-CMQDH1a9.js";
function d(e, r = !1) {
  if (e instanceof z) return d(e.innerType(), r);
  if (e instanceof k) return d(e.unwrap(), r);
  if (e instanceof A) {
    if (e._def.unknownKeys !== "strict") throw new Error("synthesis_schema_projection_open_object");
    const i = {};
    for (const [t, p] of Object.entries(e.shape))
      i[t] = { ...d(p, r), ...p.isOptional() ? {} : { required: !0 } };
    return { type: "object", properties: i, additionalProperties: !1 };
  }
  if (e instanceof L) {
    const i = [
      e._def.minLength && `Minimum items: ${e._def.minLength.value}.`,
      e._def.maxLength && `Maximum items: ${e._def.maxLength.value}.`
    ].filter(Boolean).join(" ");
    return { type: "array", items: d(e.element, r), ...i ? { description: i } : {} };
  }
  if (e instanceof T)
    return { oneOf: e.options.map((t) => d(t, r)) };
  if (e instanceof N) return { type: "string", enum: e.options };
  if (e instanceof $ && typeof e.value == "string") return { type: "string", const: e.value };
  if (e instanceof $ && typeof e.value == "number") return { type: "number", const: e.value };
  if (e instanceof $ && typeof e.value == "boolean") return { type: "boolean", const: e.value };
  if (e instanceof M) return { type: "boolean" };
  if (e instanceof Z) return { type: "null" };
  if (e instanceof C) {
    const i = e._def.checks.map((t) => t.kind === "min" ? `Minimum length: ${t.value}.` : t.kind === "datetime" ? "RFC3339 datetime with timezone required." : r && t.kind === "regex" ? `Must match regex: ${t.regex.source}.` : r && t.kind === "max" ? `Maximum length: ${t.value}.` : "").filter(Boolean).join(" ");
    return { type: "string", ...i ? { description: i } : {} };
  }
  if (e instanceof R) {
    const i = e._def.checks.map((t) => t.kind === "min" ? `Minimum: ${t.value}.` : t.kind === "max" ? `Maximum: ${t.value}.` : "").filter(Boolean).join(" ");
    return { type: "number", ...i ? { description: i } : {} };
  }
  throw new Error(`synthesis_schema_projection_unsupported:${e._def.typeName}`);
}
const V = d(U);
function G(e) {
  const r = q({ candidate: { ...d(P, !0), required: !0 } }), i = r.properties.candidate, t = i.properties?.action_intents?.items?.oneOf, p = i.properties?.action_intents, s = i.properties?.mechanism_reviews?.items;
  if (!t?.length || !s?.properties) throw new Error("synthesis_schema_projection_decision_shape_invalid");
  const E = "Before the first qualified freeze, next_review_at must be after the actual synthesis submission time and no later than the fixed window expiry; a timestamp that was future at evidence collection may become due during corrections. Do not advance as_of to hide stale inputs. After the single review, resubmit the exact frozen bytes; a due next_review_at alone is not expiry and must not be rewritten.";
  p && (p.description = `${p.description ?? ""} For EVERY declared research_candidate_v1.horizons horizon, provide separate flat and long branches for the scope (normally six for 30m/24h/72h). Never delete Action branches to bypass an error. Missing evidence remains an explicit branch with its actual gap, not a fabricated fact.`.trim());
  for (const n of t) {
    const o = n.properties?.as_of, c = n.properties?.mechanism_review_ref;
    if (!o || !c) throw new Error("synthesis_schema_projection_action_binding_missing");
    o.description = `${o.description ?? ""} Actual information cutoff; ALL actions and mechanisms in the wrapper share this same instant. This is not an individual price observed_at or the acquisition/execution deadline. All supporting inputs must already be available.`.trim(), c.description = `${c.description ?? ""} Exact review_id of a supplied mechanism with the same scope_id, horizon and cutoff=action.as_of. Never use none or delete a branch to bypass a consistency error.`.trim();
    const a = n.properties?.next_review_at;
    if (!a) throw new Error("synthesis_schema_projection_next_review_missing");
    a.description = `${a.description ?? ""} ${E}`.trim();
    for (const [f, _] of [["entry", ["entry"]], ["exit", ["exit"]], ["invalidation", ["invalidation"]]]) {
      const x = n.properties?.[f]?.items?.properties?.purpose;
      if (!x) throw new Error("synthesis_schema_projection_condition_shape_invalid");
      x.enum = [..._], x.description = `${f} condition purpose must be ${_.join(" or ")}. The current frozen Action catalog does not admit risk_upgrade as a purpose; describe that risk in original_text and use purpose exit.`;
    }
  }
  const h = i.properties?.research_candidate_v1?.properties?.horizons?.items?.properties?.next_review_at;
  if (!h) throw new Error("synthesis_schema_projection_horizon_review_missing");
  h.description = `${h.description ?? ""} ${E}`.trim();
  const v = s.properties.cutoff;
  if (!v) throw new Error("synthesis_schema_projection_mechanism_cutoff_missing");
  v.description = `${v.description ?? ""} Actual information cutoff shared across ALL action.as_of and mechanism.cutoff fields in the wrapper. Market observed_at remains a fact field and deadlines are scheduling limits, not evidence availability.`.trim();
  const D = "Exact admitted Evidence IDs from the frozen input or a successful research result, never requirement IDs, metric names, source names, node/edge/review IDs or ClaimSignal IDs. Examples of INVALID IDs: derivatives_crowding, market_regime_context, real_yield_10y. An absent metric is an unresolved question, not evidence; use an empty array when no admitted evidence exists and describe the missing observation in mechanism.unresolved. Do not replace missing refs with a convenient unrelated Evidence ID.", u = (n) => {
    if (!n) throw new Error("synthesis_schema_projection_evidence_shape_invalid");
    n.description = `${n.description ?? ""} ${D}`.trim();
  };
  for (const n of t) u(n.properties?.evidence_refs);
  const j = s.properties.edges?.items?.properties;
  u(j?.support_refs), u(j?.counter_refs), u(s.properties.priced_in_refs), u(s.properties.alternative_refs);
  const y = s.properties.nodes?.items?.properties?.refs;
  if (!y) throw new Error("synthesis_schema_projection_node_refs_missing");
  y.description = `${y.description ?? ""} Cite exact admitted Evidence IDs or exact ClaimSignal IDs supplied by this request; a ClaimSignal remains an attributed opinion. Requirement/metric names are not references. Put missing observations in unresolved.`.trim();
  const w = s.properties.unresolved;
  if (!w) throw new Error("synthesis_schema_projection_unresolved_missing");
  w.description = `${w.description ?? ""} Describe missing observations and untested alternatives here, including requirement/metric names when useful. These are questions, not authenticated evidence; never copy them into support_refs, counter_refs, alternative_refs or priced_in_refs.`.trim();
  const b = s.properties.alternative_refs;
  if (!b) throw new Error("synthesis_schema_projection_mechanism_shape_invalid");
  b.description = `${b.description ?? ""} Admitted independent Evidence IDs supporting alternative explanations; not causal-link IDs, node IDs, edge IDs, review IDs or ClaimSignal IDs. Use an empty array when no admitted evidence supports an alternative and describe the gap in unresolved.`.trim();
  const m = {}, g = (n) => {
    if (Array.isArray(n)) return n.map(g);
    if (n === null || typeof n != "object") return n;
    const o = Object.fromEntries(Object.entries(n).map(([f, _]) => [f, g(_)])), c = JSON.stringify(o);
    if (c.length < 200 || !["type", "oneOf", "anyOf", "allOf"].some((f) => f in o)) return o;
    const a = `synthesis_${I("sha256").update(c).digest("hex").slice(0, 20)}`;
    if (m[a] !== void 0 && JSON.stringify(m[a]) !== c) throw new Error("synthesis_schema_intern_collision");
    return m[a] = o, { $ref: `#/$defs/${a}` };
  }, O = g(r.properties.candidate), S = e.properties.candidate;
  return {
    ...e,
    properties: { candidate: {
      oneOf: [S, O],
      description: "Use exactly the protocol selected by the frozen request.output_schema_ref. Legacy result ref requires the old candidate; research_signal.schema.yaml#/$defs/research_decision_synthesis_v1 requires the COMPLETE new wrapper. No model-selected fallback is accepted."
    } },
    $defs: m
  };
}
function H(e) {
  const r = { ...e, properties: { ...e.properties, candidate: { oneOf: [e.properties.candidate, l.candidate] }, review_request: l.review_request } }, i = l.$defs.draft_event_probability_v1, t = { ...l.$defs, draft_event_probability_v1: { ...i, properties: {
    ...i.properties,
    outcome_given_occurrence: {
      ...i.properties.outcome_given_occurrence,
      description: "outcome_given_occurrence.conditioning_ref must equal event_probability.event_definition_ref, including kind=unavailable with probabilities=null. Use the same local_id or exact existing reference. Unknown probabilities stay null. This separate event-distribution identity does not condition ordinary market direction: keep market_event_conditioned=false when appropriate."
    }
  } } };
  return {
    type: "object",
    oneOf: [r, l.prepare, l.finalize],
    description: "Use the frozen request protocol. decision_v2: prepare one authored draft, independent foreground reviewer, then finalize by the returned prepared_call_id. Event plans use perpetual-synthesis-draft.v2 with primary_draft, typed event_plan_draft and event_plan_originals; the server derives their exact plan/comparison refs from the authenticated source call before review. Use local:event: identities only for declared local bodies; server economic refs remain exact. Never put financial plans in assumption text, hash model content or copy a generated packet. Existing full candidate forms are archived compatibility only.",
    $defs: { ...e.$defs ?? {}, ...t }
  };
}
export {
  H as a,
  G as d,
  d as p,
  V as s
};
//# sourceMappingURL=synthesis-tool-schema-BWHmyXIx.js.map
