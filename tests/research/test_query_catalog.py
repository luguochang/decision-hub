import hashlib
import json

from starlette.testclient import TestClient

from apps.research_mcp.main import compose_capability_adapters, load_capability_manifests
from packages.provider_adapters.research import ReplayResearchArchive
from packages.workbench_adapters.research_catalog import research_query_catalog
from packages.workbench_adapters.research_mcp import (
    RESEARCH_CATALOG_HTTP_PATH,
    build_research_mcp_server,
)


def _catalog():
    manifests = load_capability_manifests()
    adapters = compose_capability_adapters(manifests, ReplayResearchArchive({}, {}))
    enabled = {"market.cross_asset", "market.crypto_derivatives", "market.crypto_crowding"}
    return manifests, adapters, enabled


def test_catalog_describes_actual_routes_and_filters_disabled_or_unaudited():
    manifests, adapters, enabled = _catalog()
    catalog = research_query_catalog(manifests, adapters, enabled)
    by_id = {row["capability_id"]: row for row in catalog["capabilities"]}
    assert set(by_id) == enabled
    yahoo = next(
        r
        for r in by_id["market.cross_asset"]["routes"]
        if r["provider_id"] == "yahoo-finance-public"
    )
    assert yahoo["allowed_domains"] == ["query1.finance.yahoo.com"]
    assert set(yahoo["fields"]) == {"level", "change_5d", "return_5d"}
    gate = next(
        r
        for r in by_id["market.crypto_derivatives"]["routes"]
        if r["provider_id"] == "gateio-derivatives-public"
    )
    assert "basis" in gate["fields"]
    assert not {"basis_rate", "venue", "source_url", "observed_at"} & set(gate["fields"])
    assert not gate["requires_event_window"]
    assert research_query_catalog(manifests, adapters, set())["capabilities"] == []
    changed = [m.model_copy(update={"audit_status": "pending"}) for m in manifests]
    assert research_query_catalog(changed, adapters, enabled)["capabilities"] == []
    router = next(a for a in adapters if a.capability_id == "market.cross_asset")
    original_hash = catalog["catalog_hash"]
    router.routes = tuple(r.model_copy(update={"audit_status": "pending"}) for r in router.routes)
    revised = research_query_catalog(manifests, adapters, enabled)
    assert (
        next(r for r in revised["capabilities"] if r["capability_id"] == "market.cross_asset")[
            "routes"
        ]
        == []
    )
    assert revised["catalog_hash"] != original_hash


def test_catalog_endpoint_requires_auth_and_never_calls_gateway():
    class NoExecution:
        async def execute(self, query):
            raise AssertionError("catalog must not execute providers")

    catalog = research_query_catalog(*_catalog())
    content = {k: v for k, v in catalog.items() if k != "catalog_hash"}
    assert (
        catalog["catalog_hash"]
        == hashlib.sha256(
            json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    )
    app = build_research_mcp_server(
        NoExecution(), bridge_key="test-only", query_catalog=catalog
    ).streamable_http_app()
    with TestClient(app) as client:
        assert client.get(RESEARCH_CATALOG_HTTP_PATH).status_code == 401
        assert (
            client.get(
                RESEARCH_CATALOG_HTTP_PATH, headers={"x-decision-hub-bridge-key": "wrong"}
            ).status_code
            == 401
        )
        result = client.get(
            RESEARCH_CATALOG_HTTP_PATH, headers={"x-decision-hub-bridge-key": "test-only"}
        )
        assert result.status_code == 200
        assert result.json() == catalog
    unavailable = build_research_mcp_server(
        NoExecution(), bridge_key="test-only"
    ).streamable_http_app()
    with TestClient(unavailable) as client:
        assert (
            client.get(
                RESEARCH_CATALOG_HTTP_PATH, headers={"x-decision-hub-bridge-key": "test-only"}
            ).status_code
            == 503
        )


def _scope_database(tmp_path, *, method=True):
    from packages.kernel.decision_hub_kernel.application.research_method import (
        ResearchMethodService,
    )
    from tests.dsh_native.test_dsh_session_links import database, identity, reserved

    db = database(tmp_path / "scope.sqlite3")
    _, run_id, submit = reserved(db)
    from packages.kernel.decision_hub_kernel.persistence.db import RunRecord

    with db.session() as session:
        session.get(RunRecord, run_id).strategy_version = "research.v1"
    if method:
        ResearchMethodService(db).freeze(
            run_id,
            {
                "upstream_identity": identity().model_dump(mode="json"),
                "allowed_capabilities": ["market.cross_asset"],
                "execution_mode": "live",
            },
            request_hash=submit.request_hash,
        )
    return db, submit


def test_scoped_catalog_uses_frozen_permission_and_preserves_global_catalog(tmp_path):
    from copy import deepcopy

    from packages.workbench_adapters.research_catalog import scoped_research_query_catalog

    db, submit = _scope_database(tmp_path)
    catalog = research_query_catalog(*_catalog())
    original = deepcopy(catalog)
    scoped = scoped_research_query_catalog(catalog, db, submit.deterministic_session_id)
    assert catalog == original
    assert [c["capability_id"] for c in scoped["capabilities"]] == ["market.cross_asset"]
    assert scoped["scope"]["run_id"] == submit.run_id
    assert scoped["scope"]["request_hash"] == submit.request_hash
    assert scoped["scope"]["status"] == "bound"
    assert all(c["modes"] == ["live"] for c in scoped["capabilities"])
    assert scoped["catalog_hash"] != catalog["catalog_hash"]
    db.engine.dispose()


def test_legacy_catalog_does_not_borrow_current_permissions(tmp_path):
    from packages.kernel.decision_hub_kernel.persistence.db import RunRoleOutputRecord
    from packages.workbench_adapters.research_catalog import scoped_research_query_catalog

    db, submit = _scope_database(tmp_path, method=False)
    scoped = scoped_research_query_catalog(
        research_query_catalog(*_catalog()), db, submit.deterministic_session_id
    )
    assert scoped["capabilities"] == []
    assert scoped["scope"]["status"] == "legacy_unbound"
    with db.session() as s:
        assert s.query(RunRoleOutputRecord).count() == 0
    db.engine.dispose()


def test_scoped_catalog_rejects_wrong_session_or_corrupt_method(tmp_path):
    import pytest

    from packages.kernel.decision_hub_kernel.persistence.db import RunRoleOutputRecord
    from packages.workbench_adapters.research_catalog import scoped_research_query_catalog

    db, submit = _scope_database(tmp_path)
    catalog = research_query_catalog(*_catalog())
    with pytest.raises(ValueError, match="session_unknown"):
        scoped_research_query_catalog(catalog, db, "unknown")
    with db.session() as s:
        row = s.query(RunRoleOutputRecord).filter_by(role="research_execution_method").one()
        row.payload_json = row.payload_json.replace("market.cross_asset", "official.macro")
    with pytest.raises(ValueError, match="receipt_corrupt"):
        scoped_research_query_catalog(catalog, db, submit.deterministic_session_id)
    db.engine.dispose()


def test_scoped_http_catalog_auth_and_invalid_binding_are_fail_closed(tmp_path):
    from packages.workbench_adapters.research_catalog import scoped_research_query_catalog

    db, submit = _scope_database(tmp_path)

    class ScopedGateway:
        def scoped_query_catalog(self, catalog, session_id):
            return scoped_research_query_catalog(catalog, db, session_id)

        async def execute(self, query):
            raise AssertionError("catalog cannot invoke provider")

    app = build_research_mcp_server(
        ScopedGateway(), bridge_key="test-only", query_catalog=research_query_catalog(*_catalog())
    ).streamable_http_app()
    with TestClient(app) as client:
        params = {"research_session_id": submit.deterministic_session_id}
        assert client.get(RESEARCH_CATALOG_HTTP_PATH, params=params).status_code == 401
        headers = {"x-decision-hub-bridge-key": "test-only"}
        result = client.get(RESEARCH_CATALOG_HTTP_PATH, params=params, headers=headers)
        assert result.status_code == 200
        assert len(result.json()["capabilities"]) == 1
        assert (
            client.get(
                RESEARCH_CATALOG_HTTP_PATH,
                headers=headers,
                params={"research_session_id": "unknown"},
            ).status_code
            == 409
        )
    db.engine.dispose()


def test_route_symbols_follow_actual_adapter_allowlists_and_configuration():
    from packages.provider_adapters.macro_market.fred import FredSeriesResearchAdapter
    from packages.provider_adapters.macro_market.yahoo import _resolve_series
    from packages.provider_adapters.market.crowding import _symbol
    from packages.provider_adapters.market.gate_htx_research import _gate_contract, _htx_contract
    from packages.workbench_adapters.research_catalog import _query_inputs

    catalog = research_query_catalog(*_catalog())
    routes = {r["provider_id"]: r for c in catalog["capabilities"] for r in c["routes"]}
    yahoo = routes["yahoo-finance-public"]
    assert yahoo["symbols_required"] is True
    assert {"DXY", "US10Y", "^GSPC"} <= set(yahoo["symbols"])
    assert not {"QQQ", "WALCL", "DGS2"} & set(yahoo["symbols"])
    for symbol in yahoo["symbols"]:
        assert len(_resolve_series([symbol])) == 1
    for provider, resolver in [
        ("gateio-derivatives-public", _gate_contract),
        ("htx-derivatives-public", _htx_contract),
    ]:
        route = routes[provider]
        assert route["symbols_required"] and route["max_symbols"] == 1
        assert all(resolver([symbol]) for symbol in route["symbols"])
    # The standalone crowding metadata is derived from its actual resolver.
    from packages.provider_adapters.market.crowding import CryptoCrowdingResearchAdapter

    assert all(_symbol([s]) for s in CryptoCrowdingResearchAdapter.supported_symbols)
    fred = FredSeriesResearchAdapter(series_allowlist=frozenset({"CUSTOM"}))
    assert _query_inputs(fred)["symbols"] == ["CUSTOM"]
    assert _query_inputs(object())["symbols"] is None


def test_document_catalog_matches_real_source_policy_and_browser_scope():
    manifests, adapters, _ = _catalog()
    catalog = research_query_catalog(manifests, adapters, {"web.fetch", "browser.readback"})
    by_id = {c["capability_id"]: c["routes"][0] for c in catalog["capabilities"]}
    browser = next(a for a in adapters if a.capability_id == "browser.readback")
    for rule in by_id["browser.readback"]["sources"]:
        for requirement in rule["requirement_ids"]:
            for path in rule["allowed_paths"]:
                policy, _ = browser._source_for_url(
                    "https://" + rule["domains"][0] + path + "probe", requirement
                )
                assert policy.source_ref == rule["source_ref"]
    fetch_sources = by_id["web.fetch"]["sources"]
    fed = next(r for r in fetch_sources if r["source_ref"] == "fed.monetary_policy")
    assert "market_narrative" in fed["requirement_ids"]
    assert "macro_transmission" not in fed["requirement_ids"]
    assert "/newsevents/speech/" in fed["allowed_paths"]
    assert all(
        "/newsevents/speech/" not in r["allowed_paths"]
        for r in by_id["browser.readback"]["sources"]
    )
    assert by_id["web.fetch"]["target_url_required"] is True
    assert len(json.dumps(catalog).encode()) < 64000


def test_sources_are_intersected_with_capability_and_route_domain_scopes():
    from types import SimpleNamespace

    from packages.workbench_adapters.research_catalog import _query_inputs

    adapter = SimpleNamespace(
        source_query_catalog=[
            {
                "source_ref": "one",
                "domains": ["example.com", "outside.test"],
                "allowed_paths": ["/news/"],
                "requirement_ids": ["market_narrative"],
            }
        ]
    )
    result = _query_inputs(adapter, ["example.com"], ["api.example.com"])
    assert result["sources"][0]["domains"] == ["api.example.com"]
    assert adapter.source_query_catalog[0]["domains"] == ["example.com", "outside.test"]
    assert _query_inputs(adapter, ["unrelated.test"])["sources"] == []
    manifests, adapters, _ = _catalog()
    catalog = research_query_catalog(manifests, adapters, {"official.macro"})
    row = catalog["capabilities"][0]
    domains = {d for source in row["routes"][0]["sources"] for d in source["domains"]}
    assert domains <= set(row["allowed_domains"])
    assert "api.alternative.me" not in domains
