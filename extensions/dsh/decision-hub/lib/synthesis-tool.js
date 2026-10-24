import { createHash as _ } from "node:crypto";
import { F as f, G as m } from "./baseline-transport-CMQDH1a9.js";
import { defineTool as w, parameterSchemaSpecToJsonSchema as y } from "@deepseek-ai/dsh-tools";
import { a3 as p, a4 as b, d as h, a5 as g, a6 as S, a7 as v, a8 as I, a9 as q, O as P, aa as T, ab as A, ac as C, ad as E, V as j, ae as N, af as k } from "./provider-input-VWMvAkc1.js";
import { s as z, a as O, d as F } from "./synthesis-tool-schema-BWHmyXIx.js";
const V = "decision-hub-synthesis-tool", U = ["tools"], H = "decision_hub_synthesis_submit", R = 1e6, D = {
  candidate: {
    ...z,
    required: !0,
    description: "The complete research-synthesis-candidate.v1 object. It must use the exact request_id and Evidence IDs from the canonical request and successful research results. Follow every nested field in this schema. horizons is a top-level sibling of causal_case. Every causal link requires both confirmation and invalidation. Put a mechanism explanation inside statement; do not replace the required fields with new keys. Lists of IDs must be unique. The canonical validator additionally enforces non-empty strings, probability bounds, list bounds and timezone-aware datetimes. Missing facts remain missing; do not invent evidence or calibrated probabilities."
  }
};
function J(r = {}) {
  const l = w({
    name: H,
    description: "For decision_v2, prepare one complete authored draft and call the independent foreground reviewer. A genuine needs_revision/rejected result includes concrete findings: within the SAME original Task/gen/tool/child/deadline budgets, gather allowed evidence, revise the complete draft, prepare it again and obtain a NEW independent child review. Preserve every old attempt. Only finalize the latest approved prepared_call_id; old approvals never authorize changed packets. Product code computes references; never calculate SHA256 or copy nested packets. The following single-review instructions apply to legacy protocols. Freeze the complete final Decision Hub research synthesis after all approved evidence work is complete. A final-review-required error freezes this exact candidate; use the single budgeted reviewer, then resubmit unchanged. Invalid schema must be corrected inside this DSH session; this Tool does not fetch data, publish, notify, or trade.",
    // Preserve the original raw arguments for provider attestation and the
    // existing representation-only normalizer. The visible nested contract
    // guides new calls; strict Zod validation still checks the normalized value.
    parameters: { candidate: { type: "json" }, review_request: { type: "json" }, action: { type: "string" }, request_id: { type: "string" }, draft: { type: "json" }, prepared_call_id: { type: "string" } },
    output: {
      schema: { type: "json" },
      render: (t, e) => [{ type: "text", text: JSON.stringify(e) }]
    },
    finalizeContent(t, e) {
      if (!e.isError)
        try {
          const a = JSON.stringify(e.value);
          if (a === void 0 || Buffer.byteLength(a, "utf8") > R) return;
          const n = C.safeParse(e.value);
          if (n.success && n.data.preparation.prepared_call_id === t.callId) return [{ type: "text", text: a }];
          const s = E.safeParse(e.value);
          if (!s.success) return;
          const { candidate: c, review_gate: i } = s.data;
          return (s.data.schema_version === "decision-hub-synthesis-tool-result.v3" || s.data.schema_version === "decision-hub-synthesis-tool-result.v4") && (s.data.review_gate.review_request_json !== JSON.stringify(s.data.review_request) || j(s.data.review_gate.review_request_json) !== s.data.review_gate.review_request_sha256) || i.binding.sessionId !== t.agent?.id || i.candidate_json !== JSON.stringify(c) || i.candidate_sha256 !== _("sha256").update(i.candidate_json, "utf8").digest("hex") || (i.status === "matched" ? i.reason !== "exact_target" || i.review_receipt_hash === null || i.review_call_id === null : i.reason === "exact_target" || i.review_receipt_hash !== null || i.review_call_id !== null) ? void 0 : [{ type: "text", text: a }];
        } catch {
          return;
        }
    },
    async execute(t, e) {
      if (e.agent === void 0) throw new Error("decision_hub_synthesis_agent_required");
      if (r.reviewContext === void 0) return f.parse(p(t.candidate));
      if (t.action !== void 0) {
        const i = t.action === "prepare" ? b.parse(t) : m.parse(t), o = await r.reviewContext(e.agent, i.request_id, e.signal, e.callId);
        if (h(o.request.output_schema_ref) !== "decision_v2") throw new Error("decision_hub_cross_protocol_preparation");
        if (r.providerInput && await r.providerInput(o, e.agent.id, e.callId, t, e.signal), e.signal.throwIfAborted(), i.action === "prepare") return g(o, t, e.callId);
        const u = S(o, i.prepared_call_id, e.callId);
        return { schema_version: "decision-hub-synthesis-tool-result.v4", ...u, review_gate: v(o, u.candidate, u.review_request, e.callId) };
      }
      const a = t.candidate;
      if (typeof a != "object" || a === null || Array.isArray(a) || !("request_id" in a) || typeof a.request_id != "string" || !a.request_id) throw new Error("decision_hub_synthesis_request_required");
      const n = await r.reviewContext(e.agent, a.request_id, e.signal, e.callId);
      if (h(n.request.output_schema_ref) === "decision_v2") {
        const i = I(a), o = q(t.review_request, i);
        if (i.schema_version !== "research-decision-synthesis.v2" || o.schema_version !== "action-review-request.v2") throw new Error("decision_hub_perpetual_event_prepare_required");
        return r.providerInput && await r.providerInput(n, e.agent.id, e.callId, t, e.signal), e.signal.throwIfAborted(), {
          schema_version: "decision-hub-synthesis-tool-result.v3",
          candidate: i,
          review_request: o,
          review_gate: v(n, i, o, e.callId)
        };
      }
      if (t.review_request !== void 0) throw new Error("decision_hub_cross_protocol_review_packet");
      const s = P(n.request.output_schema_ref, a, p);
      e.signal.throwIfAborted(), r.providerInput && (await r.providerInput(n, e.agent.id, e.callId, t, e.signal), e.signal.throwIfAborted());
      const c = T(n, s, e.callId, p);
      return { schema_version: A(s) ? "decision-hub-synthesis-tool-result.v2" : "decision-hub-synthesis-tool-result.v1", candidate: s, review_gate: c };
    }
  }), d = y(D);
  return { ...l, parameters: r.reviewContext === void 0 ? { ...d } : { ...O(F(d)) } };
}
function W(r) {
  r.tools.register(J({
    reviewContext: (l, d, t, e) => k(r.root, l, d, t, e),
    providerInput: (l, d, t, e, a) => N(r.root, l, d, t, e, a)
  }));
}
export {
  H as SYNTHESIS_TOOL_NAME,
  W as apply,
  J as createSynthesisToolDefinition,
  U as inject,
  V as name,
  p as normalizeSynthesisCandidate
};
//# sourceMappingURL=synthesis-tool.js.map
