"""Describe the executing Gateway configuration without contacting providers."""

import hashlib
import json

from packages.provider_adapters.routing import ProviderCapabilityRouter


def research_query_catalog(manifests, adapters, enabled):
    by_id = {item.capability_id: item for item in adapters}
    capabilities = []
    for manifest in sorted(manifests, key=lambda item: item.capability_id):
        adapter = by_id.get(manifest.capability_id)
        if (
            manifest.capability_id not in enabled
            or adapter is None
            or manifest.audit_status != "approved"
            or manifest.license_status != "approved"
        ):
            continue
        routes = []
        if isinstance(adapter, ProviderCapabilityRouter):
            for route in adapter.routes:
                child = adapter.adapters.get(route.provider_id)
                if (
                    child is None
                    or route.audit_status != "approved"
                    or route.license_status != "approved"
                ):
                    continue
                routes.append(
                    {
                        "provider_id": route.provider_id,
                        "allowed_domains": sorted(route.allowed_domains),
                        "fields": _fields(child),
                        "modes": sorted(child.supported_modes),
                        "requires_event_window": bool(route.requires_event_window),
                        **_query_inputs(child, manifest.allowed_domains, route.allowed_domains),
                    }
                )
        else:
            routes.append(
                {
                    "provider_id": None,
                    "allowed_domains": sorted(manifest.allowed_domains),
                    "fields": _fields(adapter),
                    "modes": sorted(adapter.supported_modes),
                    "requires_event_window": False,
                    **_query_inputs(adapter, manifest.allowed_domains),
                }
            )
        capabilities.append(
            {
                "capability_id": manifest.capability_id,
                "allowed_domains": sorted(manifest.allowed_domains),
                "modes": sorted(adapter.supported_modes),
                "routes": routes,
            }
        )
    payload = {"schema_version": "research-query-catalog.v1", "capabilities": capabilities}
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {**payload, "catalog_hash": digest}


def _fields(adapter):
    fields = getattr(adapter, "supported_fields", None)
    # Missing metadata means unknown, never unrestricted fields.
    return sorted(fields) if fields is not None else None


def _query_inputs(adapter, *domain_scopes):
    symbols = getattr(adapter, "supported_symbols", None)
    symbol_fields = getattr(adapter, "symbol_fields", None)
    sources = getattr(adapter, "source_query_catalog", None)
    for scope in domain_scopes:
        if sources is None:
            break
        narrowed = []
        for source in sources:
            domains = set()
            for declared in source["domains"]:
                for allowed in scope:
                    if declared == allowed or declared.endswith("." + allowed):
                        domains.add(declared)
                    elif allowed.endswith("." + declared):
                        domains.add(allowed)
            if domains:
                narrowed.append({**source, "domains": sorted(domains)})
        sources = narrowed
    return {
        "symbols": sorted(symbols) if symbols is not None else None,
        "symbols_required": getattr(adapter, "symbols_required", None),
        "max_symbols": getattr(adapter, "max_symbols", None),
        "symbol_fields": {k: sorted(v) for k, v in symbol_fields.items()}
        if symbol_fields is not None
        else None,
        "sources": sources,
        "target_url_required": getattr(adapter, "target_url_required", None),
        "evidence_ref_required": getattr(adapter, "evidence_ref_required", None),
        "usage_notes": getattr(adapter, "usage_notes", None),
    }


def scoped_research_query_catalog(catalog, database, session_id):
    """Read frozen Run permissions; never execute providers or widen a legacy Run."""
    from packages.kernel.decision_hub_kernel.application.dsh_sessions import DshSessionLinkService
    from packages.kernel.decision_hub_kernel.application.research_method import (
        ResearchMethodService,
    )
    from packages.kernel.decision_hub_kernel.application.research_pack import ResearchPackService
    from packages.kernel.decision_hub_kernel.persistence.db import RunRecord

    link = DshSessionLinkService(database).get_by_session(session_id)
    if link is None:
        raise ValueError("research_catalog_session_unknown")
    with database.session() as session:
        run = session.get(RunRecord, link.run_id)
        if run is None or run.strategy_version != "research.v1":
            raise ValueError("research_catalog_run_invalid")
    method = ResearchMethodService(database).get(link.run_id)
    if method is not None:
        definition = method["definition"]
        if (
            method["request_hash"] != link.request_hash
            or definition["upstream_identity"]["plugin_build_hash"]
            != link.upstream_identity.plugin_build_hash
        ):
            raise ValueError("research_catalog_method_mismatch")
        if definition.get("request_pack_hash"):
            pack = ResearchPackService(database).get(link.run_id)
            if pack is None or pack["definition_hash"] != definition["request_pack_hash"]:
                raise ValueError("research_catalog_pack_mismatch")
        allowed = definition.get("allowed_capabilities")
        mode = definition.get("execution_mode")
        if (
            not isinstance(allowed, list)
            or not all(isinstance(x, str) for x in allowed)
            or mode not in {"live", "replay"}
        ):
            raise ValueError("research_catalog_scope_invalid")
    else:
        # Old sessions can still be opened, but get no invented current permissions.
        allowed, mode = [], None
    capabilities = []
    for item in catalog["capabilities"]:
        if item["capability_id"] not in allowed or mode not in item["modes"]:
            continue
        capabilities.append(
            {
                **item,
                "modes": [mode],
                "routes": [
                    {**route, "modes": [mode]} for route in item["routes"] if mode in route["modes"]
                ],
            }
        )
    payload = {
        "schema_version": "research-query-catalog.v1",
        "capabilities": capabilities,
        "scope": {
            "run_id": link.run_id,
            "dsh_session_id": link.dsh_session_id,
            "request_hash": link.request_hash,
            "generation": link.generation,
            "status": "bound" if method else "legacy_unbound",
            "method_hash": method["method_hash"] if method else None,
            "execution_mode": mode,
        },
    }
    return {
        **payload,
        "catalog_hash": hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }
