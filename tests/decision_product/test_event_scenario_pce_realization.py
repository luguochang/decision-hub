"""Genuine HTML plus controlled RSS and private in-memory native capture rows."""

from __future__ import annotations

import copy
import importlib
import json
import socket
from collections.abc import Iterator
from datetime import timedelta

import pytest
from pce_realization_support import (
    OBSERVED,
    Native,
    article,
    canonical_hash,
    feed,
    inputs,
    make_native,
)


@pytest.fixture
def native(monkeypatch: pytest.MonkeyPatch) -> Iterator[Native]:
    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("network_forbidden_in_pce_adapter_test")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    value, _ = make_native()
    try:
        yield value
    finally:
        value.session.close()
        value.engine.dispose()


def test_original_dispatch_authenticates_pce_without_backdating_known_at(native: Native) -> None:
    native.seed()
    value = native.read()
    assert value is not None
    actual = value["realization"]
    assert {row["metric_id"]: row["value"] for row in actual["metrics"]} == {
        "headline_mom": "0.3", "core_mom": "0.2", "headline_yoy": "3.4", "core_yoy": "3",
    }
    assert actual["event"] == inputs()[0]["event"]
    assert actual["released_at"] == actual["public_at"] == "2026-09-30T12:30:00Z"
    assert actual["received_at"] == "2026-10-26T01:00:03Z"
    assert actual["known_at"] == "2026-10-26T01:00:05Z"
    evidence = value["source_evidence"]
    assert evidence["observation_basis"] == "first_retained_native_observation"
    assert evidence["global_first_release_status"] == "not_established"
    assert actual["source_ref"]["hash"] == canonical_hash(evidence)


def test_rss_late_publication_does_not_replace_article_release_clock(native: Native) -> None:
    native.seed(raw_feed=feed().replace(b"08:30:00", b"08:31:00"))
    value = native.read()
    assert value is not None
    assert value["realization"]["released_at"] == "2026-09-30T12:30:00Z"
    assert value["realization"]["public_at"] == "2026-09-30T12:31:00Z"


def test_rss_without_explicit_timezone_cannot_borrow_machine_timezone(native: Native) -> None:
    native.seed(raw_feed=feed().replace(
        b"Wed, 30 Sep 2026 08:30:00 -0400", b"2026-10-25T00:00:00",
    ))
    assert native.read() is None


def test_duplicate_declared_publisher_clocks_are_not_last_value_wins(native: Native) -> None:
    raw = feed().replace(b"</item>", b"<pubDate>Wed, 30 Sep 2026 08:30:00 -0400</pubDate></item>")
    native.seed(raw_feed=raw)
    with pytest.raises(ValueError, match="pce_release_publisher_clock_ambiguous"):
        native.read()


@pytest.mark.parametrize("variant", ["duplicate_title", "hidden_target_item"])
def test_raw_rss_identity_ambiguity_cannot_be_hidden_by_feed_parser(
    native: Native, variant: str,
) -> None:
    raw = feed()
    if variant == "duplicate_title":
        raw = raw.replace(b"<guid>", b"<title>Personal Income and Outlays, July 2026</title><guid>")
    else:
        raw = raw.replace(b"</channel>", b"<item><link>https://www.bea.gov/news/2026/"
                          b"personal-income-and-outlays-august-2026</link></item></channel>")
    native.seed(raw_feed=raw)
    with pytest.raises(ValueError, match="pce_release_publisher_item_ambiguous"):
        native.read()


def test_same_plan_and_identical_repeat_keep_first_receipt(native: Native) -> None:
    native.seed()
    first = native.read()
    native.seed(name="two", offset=10)
    plan, originals = inputs()
    before = copy.deepcopy((plan, originals))
    assert native.read(plan=plan, originals=originals) == first
    assert (plan, originals) == before


def test_conflicting_release_does_not_rewrite_earlier_cutoff(native: Native) -> None:
    native.seed()
    first = native.read(cutoff_at=OBSERVED + timedelta(seconds=6))
    changed = article().replace(b"increased 0.3 percent", b"increased 0.4 percent")
    changed = changed.replace(b">0.3</td>", b">0.4</td>")
    native.seed(name="two", offset=10, raw_article=changed)
    assert native.read(cutoff_at=OBSERVED + timedelta(seconds=6)) == first
    with pytest.raises(ValueError, match="pce_release_observed_vintage_conflict"):
        native.read()


def test_changed_bea_release_identity_is_not_merged_as_identical_repeat(native: Native) -> None:
    native.seed()
    old = "BEA 26–43".encode()
    assert old in article()
    native.seed(name="two", offset=10, raw_article=article().replace(old, b"BEA 26-44"))
    with pytest.raises(ValueError, match="pce_release_observed_vintage_conflict"):
        native.read()


@pytest.mark.parametrize("variant", ["no_pubdate", "no_selected_url", "wrong_title"])
def test_missing_publisher_or_selected_item_stays_unknown(native: Native, variant: str) -> None:
    raw = feed()
    if variant == "no_pubdate":
        raw = raw.replace(b"<pubDate>Wed, 30 Sep 2026 08:30:00 -0400</pubDate>", b"")
    elif variant == "no_selected_url":
        raw = raw.replace(b"august-2026</link>", b"july-2026</link>")
    else:
        raw = raw.replace(
            b"Personal Income and Outlays, August", b"Personal Income and Outlays, July",
        )
    native.seed(raw_feed=raw)
    assert native.read() is None


@pytest.mark.parametrize("field", ["family", "stage_id", "reference_period", "source_id", "unit"])
def test_rule_cannot_borrow_another_frozen_identity(native: Native, field: str) -> None:
    native.seed()
    plan, originals = inputs()
    if field == "unit":
        originals["rule"]["metrics"][0][field] = "percentage_point"
    else:
        originals["rule"][field] = "other"
    plan["event"]["observation_rule_ref"]["hash"] = canonical_hash(originals["rule"])
    with pytest.raises(ValueError, match="pce_release_rule"):
        native.read(plan=plan, originals=originals)


def test_changed_rule_original_does_not_reuse_frozen_hash(native: Native) -> None:
    native.seed()
    plan, originals = inputs()
    originals["rule"]["reference_period"] = "2025-08"
    with pytest.raises(ValueError, match="event_actual_observation_rule_original_missing"):
        native.read(plan=plan, originals=originals)


@pytest.mark.parametrize("target", ["rss", "article"])
def test_changed_capture_bytes_are_rejected(native: Native, target: str) -> None:
    _, rss, html = native.seed()
    capture = rss if target == "rss" else html
    assert capture.body_ref is not None
    native.archive.values[capture.body_ref] += b"tampered"
    with pytest.raises(ValueError, match="pce_release_capture_original"):
        native.read()


@pytest.mark.parametrize(
    "field", ["body_ref", "body_hash", "byte_count", "status_code", "adapter_version"],
)
def test_capture_native_metadata_cannot_be_substituted(native: Native, field: str) -> None:
    _, _, row = native.seed()
    setattr(row, field, 0 if field in {"byte_count", "status_code"} else "foreign")
    native.session.commit()
    with pytest.raises(ValueError, match="pce_release_capture_original"):
        native.read()


def test_snapshot_must_name_this_rss_body(native: Native) -> None:
    attempt, _, _ = native.seed()
    snapshot = json.loads(attempt.content_snapshot_json or "{}")
    snapshot["content_hash"] = "0" * 64
    attempt.content_snapshot_json = json.dumps(snapshot)
    native.session.commit()
    with pytest.raises(ValueError, match="pce_release_feed_original"):
        native.read()


def test_future_known_attempt_is_not_visible_at_earlier_cutoff(native: Native) -> None:
    native.seed()
    assert native.read(cutoff_at=OBSERVED + timedelta(seconds=4)) is None


@pytest.mark.parametrize("kind", ["rss", "article"])
@pytest.mark.parametrize("clock", ["started_at", "completed_at", "recorded_at"])
def test_capture_clock_outside_attempt_is_rejected(native: Native, kind: str, clock: str) -> None:
    _, rss, html = native.seed()
    row = rss if kind == "rss" else html
    setattr(row, clock, OBSERVED + timedelta(seconds=-1 if clock == "started_at" else 10))
    native.session.commit()
    with pytest.raises(ValueError, match="pce_release_(capture|feed)_original"):
        native.read()


def test_feed_cannot_finish_after_article_fetch_started(native: Native) -> None:
    _, rss, _ = native.seed()
    rss.completed_at = OBSERVED + timedelta(seconds=3)
    rss.recorded_at = OBSERVED + timedelta(seconds=4)
    native.session.commit()
    with pytest.raises(ValueError, match="pce_release_feed_original"):
        native.read()


@pytest.mark.parametrize("field", ["parsed_count", "parse_status", "parser_version"])
def test_feed_snapshot_must_match_installed_parser_result(native: Native, field: str) -> None:
    attempt, _, _ = native.seed()
    snapshot = json.loads(attempt.content_snapshot_json or "{}")
    snapshot[field] = 0 if field == "parsed_count" else "invalid"
    attempt.content_snapshot_json = json.dumps(snapshot)
    native.session.commit()
    with pytest.raises(ValueError, match="pce_release_feed_original"):
        native.read()


def test_missing_source_feed_cannot_be_replaced_by_article_only(native: Native) -> None:
    _, rss, _ = native.seed()
    native.session.delete(rss)
    native.session.commit()
    assert native.read() is None


def test_rss_publication_cannot_be_in_future_of_feed_receipt(native: Native) -> None:
    native.seed(raw_feed=feed().replace(
        b"Wed, 30 Sep 2026 08:30:00 -0400", b"Tue, 27 Oct 2026 08:30:00 -0400",
    ))
    with pytest.raises(ValueError, match="pce_release_public_clock_invalid"):
        native.read()


def test_rss_publication_cannot_precede_declared_release(native: Native) -> None:
    native.seed(raw_feed=feed().replace(b"08:30:00", b"08:29:00"))
    with pytest.raises(ValueError, match="pce_release_public_clock_invalid"):
        native.read()


def test_other_fixed_release_clock_is_not_selected(native: Native) -> None:
    native.seed()
    plan, originals = inputs()
    plan["event"]["scheduled_at"] = "2026-09-30T12:31:00Z"
    assert native.read(plan=plan, originals=originals) is None


def test_duplicate_same_attempt_article_is_not_arbitrarily_chosen(native: Native) -> None:
    _, _, row = native.seed()
    from packages.kernel.decision_hub_kernel.persistence.db import RawCaptureRecord

    native.session.add(RawCaptureRecord(**{
        column.name: getattr(row, column.name) for column in row.__table__.columns
        if column.name != "capture_id"
    }, capture_id="duplicate"))
    native.session.commit()
    with pytest.raises(ValueError, match="pce_release_.*ambiguous"):
        native.read()


def test_capture_evidence_matches_original_main_repository_wire(native: Native) -> None:
    _, rss, html = native.seed()
    value = native.read()
    assert value is not None
    original = importlib.import_module(
        "packages.kernel.decision_hub_kernel.persistence.action_quote_repository",
    )
    assert value["source_evidence"]["rss_capture"] == original._capture(rss).payload()
    assert value["source_evidence"]["article_capture"] == original._capture(html).payload()
