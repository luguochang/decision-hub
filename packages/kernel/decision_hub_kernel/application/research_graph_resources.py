"""Finite repository resources required by captured Python consumers."""

import ast
from collections.abc import Collection

RESOURCE_SOURCE_REF = (
    "packages/kernel/decision_hub_kernel/application/research_graph_resources.py"
)


def graph_resource_inputs() -> tuple[tuple[str, str], ...]:
    return (
        (
            "packages/kernel/decision_hub_kernel/application/perpetual_close_source.py",
            "docs/design/decision-product-control-2026-10-17/02_DECISION_METHOD_AND_EVALUATION.md",
        ),
        (
            "packages/kernel/decision_hub_kernel/application/positioning_features.py",
            "packs/positioning/thresholds.v1.yaml",
        ),
        (
            "packages/kernel/decision_hub_kernel/ports/positioning_full.py",
            "packs/positioning/full-thresholds.yaml",
        ),
    )


def graph_resource_refs(source_refs: Collection[str] | None = None) -> tuple[str, ...]:
    return tuple(
        resource for consumer, resource in graph_resource_inputs()
        if source_refs is None or consumer in source_refs
    )


def read_graph_resource_refs(
    payload: bytes | None, source_refs: Collection[str],
) -> tuple[str, ...]:
    """Plan captured declarations without importing or executing a producer."""
    if payload is None:
        return ()
    try:
        definitions = [
            node for node in ast.parse(payload).body
            if isinstance(node, ast.FunctionDef) and node.name == "graph_resource_inputs"
        ]
        if len(definitions) != 1:
            raise ValueError("declaration")
        returns = [node for node in definitions[0].body if isinstance(node, ast.Return)]
        if len(returns) != 1 or returns[0].value is None:
            raise ValueError("declaration")
        declared = ast.literal_eval(returns[0].value)
        current = graph_resource_inputs()
        if declared == current:
            active = current
        elif declared == current[:-1]:
            active = current[:-1]
        else:
            raise ValueError("declaration")
    except (SyntaxError, ValueError, TypeError) as error:
        raise ValueError("research_graph_resource_declaration_invalid") from error
    return tuple(resource for consumer, resource in active if consumer in source_refs)
