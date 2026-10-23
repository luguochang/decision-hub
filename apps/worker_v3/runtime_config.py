"""显式新运行时配置；认证 URL 不进入 repr，PAPER 政策只首次创建。"""

import os
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from apps.api_v3.config import database_path
from packages.core_v3.errors import CoreError, ErrorCode
from packages.core_v3.forecast.plan_cost_models import PaperCostPolicy, initial_paper_cost_policy


@dataclass(frozen=True)
class RuntimeConfig:
    db_path: Path
    launch_url: str | None = field(default=None, repr=False)
    workspace_path: Path = field(default_factory=lambda: Path.cwd().resolve())
    preset: str = "decision-hub-v3"

    def __post_init__(self) -> None:
        object.__setattr__(self, "db_path", self.db_path.resolve())
        object.__setattr__(self, "workspace_path", self.workspace_path.resolve())
        if self.launch_url is not None:
            try:
                parsed = urlsplit(self.launch_url)
                query = parse_qs(parsed.query, keep_blank_values=True)
                if (
                    parsed.scheme not in {"http", "https"}
                    or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                    or parsed.username is not None
                    or parsed.password is not None
                    or parsed.path not in {"", "/"}
                    or parsed.fragment
                    or set(query) != {"token"}
                    or len(query["token"]) != 1
                    or not query["token"][0]
                ):
                    raise ValueError
                _ = parsed.port
            except ValueError:
                raise ValueError("DSH 启动配置须为显式本机认证入口。") from None

    @classmethod
    def from_environment(cls, db_path: Path | None = None) -> "RuntimeConfig":
        return cls(db_path or database_path(), launch_url=os.environ.get("DSH_LAUNCH_URL") or None)

    @property
    def reports_directory(self) -> Path:
        return self.db_path.parent / "reports"

    @property
    def policy_path(self) -> Path:
        return self.db_path.parent / "config" / "paper_cost_policy.json"


def load_paper_policy(path: Path, clock: Callable[[], datetime]) -> PaperCostPolicy:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        content = initial_paper_cost_policy(clock()).model_dump_json().encode("utf-8")
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    try:
        return PaperCostPolicy.model_validate_json(path.read_bytes())
    except (ValueError, OSError):
        raise CoreError(
            ErrorCode.FEATURE_NOT_FOUND,
            "持久化 PAPER 成本政策无效，拒绝自动重置。",
            reason="paper_policy_invalid",
        ) from None


def proxy_from_settings(enabled: bool, server: str) -> str | None:
    if not enabled or not server.strip():
        return None
    if "=" in server:
        entries = dict(part.split("=", 1) for part in server.split(";") if "=" in part)
        server = entries.get("https", entries.get("http", ""))
    if not server:
        return None
    return server if "://" in server else "http://" + server


def registry_proxy() -> str | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        ) as key:
            enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
            server = winreg.QueryValueEx(key, "ProxyServer")[0]
            return proxy_from_settings(bool(enabled), str(server))
    except OSError:
        return None
