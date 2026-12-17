"""Closed registry; probability execution requires independent producer and math originals."""

CHECKER_REGISTRY_VERSION = "research-policy-checker-registry.v1"
CITATION_EXECUTOR_VERSION = "research-policy-probability-executor.v6"
RULE_VERSION = "1.0.0"
GATE_RULE_IDS = frozenset(
    {
        "pit",
        "frozen-hard-coverage",
        "citation-membership",
        "citation-authority",
        "citation-precision-review",
        "gap-to-tool-continuation",
        "bounded-stop-consistency",
    }
)
RUBRIC_RULE_IDS = frozenset(
    {
        "causal-chain-structure",
        "causal-quality-review",
        "counter-thesis-quality-review",
        "horizon-contract",
        "probability-provenance",
        "kernel-cap",
        "execution-permission",
    }
)
REGISTERED_RULE_IDS = tuple(sorted(GATE_RULE_IDS | RUBRIC_RULE_IDS))
NONBLOCKING_RULE_IDS = frozenset(
    {
        "causal-chain-structure",
        "causal-quality-review",
        "counter-thesis-quality-review",
    }
)
SCOPE_KINDS = frozenset({"event", "current_snapshot", "historical_review"})
