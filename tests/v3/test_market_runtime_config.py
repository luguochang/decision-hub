"""运行配置不泄露启动凭据，政策的首次真实时点跨重启不变。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from apps.worker_v3.runtime_config import RuntimeConfig, load_paper_policy, proxy_from_settings
from packages.core_v3.errors import CoreError


def test_explicit_config_and_secret_safe_repr(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DSH_LAUNCH_URL", raising=False)
    assert RuntimeConfig.from_environment(db_path).launch_url is None
    monkeypatch.setenv("DSH_LAUNCH_URL", "http://127.0.0.1:4848/?token=secret-launch-key")
    config = RuntimeConfig.from_environment(db_path)
    assert config.launch_url == "http://127.0.0.1:4848/?token=secret-launch-key"
    assert "secret-launch-key" not in repr(config)
    assert config.reports_directory == db_path.parent / "reports"


@pytest.mark.parametrize("value", ["https://remote.test/?token=secret", "http://u:p@localhost/"])
def test_bad_launch_config_has_safe_error(db_path: Path, value: str) -> None:
    with pytest.raises(ValueError) as caught:
        RuntimeConfig(db_path, launch_url=value)
    assert value not in str(caught.value)


def test_policy_reopen_preserves_configured_at_and_bytes(tmp_path: Path) -> None:
    path = tmp_path / "config" / "paper_cost_policy.json"
    now = datetime(2026, 1, 1, tzinfo=UTC)
    first = load_paper_policy(path, lambda: now)
    original = path.read_bytes()
    second = load_paper_policy(path, lambda: now + timedelta(days=3))
    assert second == first and second.configured_at == now
    assert path.read_bytes() == original
    assert first.taker_entry_rate == first.taker_exit_rate == "0.0005"
    path.write_bytes(b"broken-policy")
    with pytest.raises(CoreError):
        load_paper_policy(path, lambda: now + timedelta(days=4))
    assert path.read_bytes() == b"broken-policy"


def test_public_proxy_parsing_prefers_https_and_never_applies_to_native() -> None:
    assert proxy_from_settings(False, "secret-proxy:8080") is None
    assert proxy_from_settings(True, "127.0.0.1:7890") == "http://127.0.0.1:7890"
    assert proxy_from_settings(True, "http=a:80;https=b:81;socks=c:82") == "http://b:81"
    assert proxy_from_settings(True, "socks=c:82") is None
