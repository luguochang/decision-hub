"""Owned file-copy controls; NOT an actual legacy consumer/replay test."""
import base64
from pathlib import Path

import pytest

from packages.kernel.decision_hub_kernel.application import research_graph_history_versions as history
from packages.kernel.decision_hub_kernel.application.research_publication_resources import (
    AuthenticatedResourceClosure, FrozenResource, OriginalPublicationResourceAuthority,
    ResourceBounds, sha,
)
from packages.kernel.decision_hub_kernel.application.research_publication_resource_stage import OwnedPublicationResourceStage


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    authority = OriginalPublicationResourceAuthority(trusted_root=history._CURRENT_ROOT,
        bounds=ResourceBounds(20, 10000, 20000))
    # Explicit private code-provider seam. No genuine registered loader is
    # replaced/executed, no bundle source is compiled, no Root data is read.
    normal_code = b"# private fresh normal-source provider\n"
    original_receipt = b'{"repository_root":"E:/original-logical-root"}'
    entries = (
        FrozenResource("selected-installation", "code.py", "archive/code.py", sha(normal_code), len(normal_code), "source_attestation"),
        FrozenResource("selected-installation", "receipt.json", "archive/receipt.json", sha(original_receipt), len(original_receipt), "data_resource"),
        FrozenResource("current-root", "receipt.json", "current/receipt.json", sha(original_receipt), len(original_receipt), "data_resource"),
    )
    closure = AuthenticatedResourceClosure("private-stage-issuer", str(history._CURRENT_ROOT), "run-stage",
        "receipt.json", "a" * 64, "registry.json", "b" * 64, "c" * 64, "d" * 64, entries, "e" * 64)
    authority._issued[closure.nonce] = closure
    sources = [{"relative_ref": item.physical_ref, "sha256": item.sha256, "bytes": item.bytes,
        "base64": base64.b64encode(normal_code if item.purpose == "source_attestation" else original_receipt).decode()}
        for item in entries]
    resources = authority.authorize_frozen(closure, sources)
    calls = []
    def normal_source(actual, namespace, reference):
        assert actual is closure and (namespace, reference) == ("selected-installation", "code.py")
        calls.append((namespace, reference))
        return normal_code
    monkeypatch.setattr(authority, "read_normal_source", normal_source)
    return authority, resources, normal_code, original_receipt, calls


def test_owned_stage_keeps_absolute_identity_bytes_and_uses_normal_code_only(candidate, tmp_path):
    authority, resources, code, receipt, calls = candidate
    stage = OwnedPublicationResourceStage(parent=tmp_path, authority=authority, resources=resources,
        bounds=ResourceBounds(20, 10000, 20000))
    with stage as description:
        assert (description.selected_root / "receipt.json").read_bytes() == receipt
        assert (description.current_root / "receipt.json").read_bytes() == receipt
        assert (description.selected_root / "code.py").read_bytes() == code
        assert description.selected_loader_payloads["code.py"] == code
        assert description.logical_repository_root == resources.closure.repository_root
        with pytest.raises(TypeError):
            description.selected_loader_payloads["new.py"] = b"x"
        path = stage.path
    assert calls and not path.exists()
    assert resources.requests == [("selected-installation", "receipt.json", sha(receipt)),
        ("current-root", "receipt.json", sha(receipt))]


def test_stage_data_mutation_is_refused_before_cleanup(candidate, tmp_path):
    authority, resources, *_ = candidate
    stage = OwnedPublicationResourceStage(parent=tmp_path, authority=authority, resources=resources,
        bounds=ResourceBounds(20, 10000, 20000))
    with pytest.raises(ValueError, match="file_bytes_changed"):
        with stage as description:
            path = stage.path
            (description.selected_root / "receipt.json").write_bytes(b"changed")
    assert not path.exists()


def test_no_data_fallback_when_exact_frozen_resource_is_missing(candidate, tmp_path):
    authority, resources, *_ = candidate
    missing = next(item for key, item in resources._entries.items() if key == ("selected-installation", "receipt.json"))
    resources._entries = {key: item for key, item in resources._entries.items() if item is not missing}
    with pytest.raises(ValueError, match="frozen_resource_missing"):
        with OwnedPublicationResourceStage(parent=tmp_path, authority=authority, resources=resources,
                bounds=ResourceBounds(20, 10000, 20000)):
            pass
    assert not list(tmp_path.iterdir())
