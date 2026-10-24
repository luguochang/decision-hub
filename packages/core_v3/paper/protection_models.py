"""纯保护规则和退出候选；不证明原件、用户确认或持久退出归属。"""

from datetime import datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from packages.core_v3.paper.execution_models import ExecutionModel, PositionSide
from packages.core_v3.paper.models import PositiveText, Sha256, Symbol, digest, number, utc
from packages.core_v3.paper.order_models import uuid_text

type ProtectionReason = Literal["stop", "invalidation", "expiry", "take_profit"]
PRIORITY: tuple[ProtectionReason, ...] = ("stop", "invalidation", "expiry", "take_profit")


class ProtectionModel(ExecutionModel):
    @field_validator(
        "held_expires_at",
        "exit_order_valid_until",
        "invalidate_at",
        "next_cursor_close_at",
        check_fields=False,
    )
    @classmethod
    def protection_clock(cls, value: datetime | None) -> datetime | None:
        return None if value is None else utc(value)


class ProtectionRules(ProtectionModel):
    schema_version: Literal[1] = 1
    protection_id: str
    position_id: str
    revision: int = Field(ge=1, strict=True)
    symbol: Symbol
    side: PositionSide
    entry_price: PositiveText
    stop_price: PositiveText
    take_profit_price: PositiveText
    invalidation_price: PositiveText | None
    invalidation_operator: Literal["ge", "le"] | None
    invalidate_at: datetime | None
    unsupported_invalidations: tuple[str, ...]
    configured_at: datetime
    activation_at: datetime
    held_expires_at: datetime
    exit_order_valid_until: datetime
    instrument_observation_id: Sha256
    rule_observation_id: Sha256
    provenance: Literal["unverified_declaration"] = "unverified_declaration"
    quantity_policy: Literal["remaining_owned_position_only"] = "remaining_owned_position_only"
    arbitration: Literal["stop_invalidation_expiry_take_profit"] = (
        "stop_invalidation_expiry_take_profit"
    )

    @field_validator("protection_id")
    @classmethod
    def canonical_id(cls, value: str) -> str:
        return uuid_text(value)

    @model_validator(mode="after")
    def geometry_and_clock(self) -> Self:
        stop, entry, target = map(
            number, (self.stop_price, self.entry_price, self.take_profit_price)
        )
        if not (stop < entry < target if self.side == "long" else target < entry < stop):
            raise ValueError("保护阈值必须围绕真实入场价保持明确方向，不自动移动或舍入。")
        if (
            self.configured_at > self.activation_at
            or self.exit_order_valid_until <= max(self.activation_at, self.held_expires_at)
            or (self.invalidation_price is None) != (self.invalidation_operator is None)
            or len(set(self.unsupported_invalidations)) != len(self.unsupported_invalidations)
            or any(not value.strip() for value in self.unsupported_invalidations)
        ):
            raise ValueError("保护政策、独立退出窗口或失效声明不完整。")
        return self

    @property
    def sha256(self) -> str:
        return digest(self.model_dump(mode="json", warnings="error"))


class ProtectionCondition(ProtectionModel):
    condition_id: str = Field(min_length=1)
    kind: ProtectionReason
    state: Literal["met", "unmet", "unknown"]
    reason: str = Field(min_length=1)


class ProtectionDecision(ProtectionModel):
    rules_sha256: Sha256
    as_of: datetime
    exit_order_valid_until: datetime
    conditions: tuple[ProtectionCondition, ...]
    hits: tuple[ProtectionReason, ...]
    choice: ProtectionReason | None
    action: Literal["wait", "exit_candidate", "overdue"]
    bar_observation_id: Sha256 | None
    next_cursor_close_at: datetime | None
    ambiguous_stop_first: bool
    basis: Literal["unverified_paper_protection_candidate"] = (
        "unverified_paper_protection_candidate"
    )
    requires_original_verification: Literal[True] = True
    requires_persisted_exit_claim: Literal[True] = True
    execution_authorized: Literal[False] = False

    @field_validator(
        "requires_original_verification",
        "requires_persisted_exit_claim",
        "execution_authorized",
        mode="before",
    )
    @classmethod
    def exact_permission_flag(cls, value: object) -> bool:
        if type(value) is not bool:
            raise ValueError("保护候选许可标志必须是明确布尔值，数字不能替代。")
        return value

    @model_validator(mode="after")
    def reasons_match(self) -> Self:
        observed = {row.kind for row in self.conditions if row.state == "met"}
        expected = tuple(reason for reason in PRIORITY if reason in observed)
        expected_action = (
            "wait"
            if not expected
            else "overdue"
            if self.as_of >= self.exit_order_valid_until
            else "exit_candidate"
        )
        if (
            self.hits != expected
            or self.choice != (expected[0] if expected else None)
            or self.action != expected_action
            or len({row.condition_id for row in self.conditions}) != len(self.conditions)
            or self.ambiguous_stop_first != ("stop" in observed and "take_profit" in observed)
        ):
            raise ValueError("退出原因、固定仲裁和候选状态必须与逐条件结果一致。")
        return self
