"""显式配置引用与运行期秘密分离，导入时不读取文件或环境。"""

import os
import re
from dataclasses import dataclass, field
from email.utils import parseaddr
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, TypeAdapter

from packages.core_v3.monitoring.models import (
    Digest,
    MonitorModel,
    NotificationTarget,
    ProfileId,
    digest,
)
from packages.core_v3.monitoring.notification_models import Channel


class SmtpSettings(MonitorModel):
    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535, strict=True)
    tls: Literal["starttls", "ssl"]
    sender_reference: ProfileId
    username_reference: ProfileId | None = None


class NotificationProfile(MonitorModel):
    profile_id: ProfileId
    revision: int = Field(ge=1, strict=True)
    channel: Channel
    destination_reference: ProfileId
    destination_sha256: Digest
    credential_reference: ProfileId | None = None
    ack_contract: Literal["notification_ack_v1"] | None = None
    smtp: SmtpSettings | None = None

    @property
    def target(self) -> NotificationTarget:
        return NotificationTarget(
            channel=self.channel, profile_id=self.profile_id, profile_revision=self.revision
        )

    @property
    def sha256(self) -> str:
        return digest(self.model_dump(mode="json"))


@dataclass(frozen=True, repr=False)
class ResolvedTarget:
    destination: SecretStr
    credential: SecretStr | None = field(default=None, repr=False)
    sender: SecretStr | None = field(default=None, repr=False)
    username: SecretStr | None = field(default=None, repr=False)

    @property
    def destination_sha256(self) -> str:
        return digest(
            {
                "destination": self.destination.get_secret_value(),
                "sender": None if self.sender is None else self.sender.get_secret_value(),
            }
        )

    @property
    def secrets(self) -> tuple[str, ...]:
        return tuple(
            x.get_secret_value()
            for x in (self.credential, self.username)
            if x is not None and x.get_secret_value()
        )


def load_profiles(path: Path) -> tuple[NotificationProfile, ...]:
    values = TypeAdapter(tuple[NotificationProfile, ...]).validate_json(
        path.read_bytes(), strict=True
    )
    if len({(x.channel, x.profile_id, x.revision) for x in values}) != len(values):
        raise ValueError("同渠道profile版本不能重复。")
    return values


def resolve_environment(profile: NotificationProfile) -> ResolvedTarget:
    def required(name: str | None) -> SecretStr | None:
        if name is None:
            return None
        value = os.environ.get(name)
        if not value:
            raise LookupError("notification_configuration_unavailable")
        return SecretStr(value)

    destination = required(profile.destination_reference)
    assert destination is not None
    return ResolvedTarget(
        destination,
        required(profile.credential_reference),
        required(None if profile.smtp is None else profile.smtp.sender_reference),
        required(None if profile.smtp is None else profile.smtp.username_reference),
    )


def validate_target(profile: NotificationProfile, target: ResolvedTarget) -> None:
    """只核显式路由，不解析DNS、不连接渠道。"""
    if target.destination_sha256 != profile.destination_sha256:
        raise ValueError("destination_mismatch")
    if target.credential is not None and (
        profile.credential_reference is None
        or not target.credential.get_secret_value()
        or any(char in target.credential.get_secret_value() for char in "\r\n")
    ):
        raise ValueError("notification_credential_invalid")
    destination = target.destination.get_secret_value()
    if not destination or any(char in destination for char in "\r\n"):
        raise ValueError("destination_invalid")
    if profile.channel == "webhook":
        parsed = urlsplit(destination)
        _port = parsed.port
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ValueError("webhook_url_invalid")
        if profile.credential_reference is not None and target.credential is None:
            raise ValueError("webhook_credential_missing")
    elif profile.channel == "telegram":
        token = None if target.credential is None else target.credential.get_secret_value()
        if not re.fullmatch(r"-?[1-9][0-9]*", destination) or token is None:
            raise ValueError("telegram_configuration_invalid")
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise ValueError("telegram_credential_invalid")
    else:
        smtp = profile.smtp
        sender = None if target.sender is None else target.sender.get_secret_value()
        if smtp is None or sender is None or any(x in smtp.host for x in "\r\n/@:"):
            raise ValueError("smtp_configuration_invalid")
        for address in (destination, sender):
            if any(char in address for char in "\r\n") or parseaddr(address)[1] != address:
                raise ValueError("email_address_invalid")
            if not re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+", address):
                raise ValueError("email_address_invalid")
        if smtp.username_reference is not None and (
            target.username is None or target.credential is None
        ):
            raise ValueError("smtp_credential_missing")
