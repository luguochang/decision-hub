"""只接受完整命令；HTTP JSON 不改变已有领域 canonical。"""

from pydantic import Field

from packages.core_v3.monitoring.models import MonitorModel, MonitorSpec


class MonitorCreate(MonitorModel):
    monitor_id: str
    command_id: str
    spec: MonitorSpec


class MonitorDisable(MonitorModel):
    command_id: str
    expected_revision: int = Field(ge=1, strict=True)
    expected_generation: int = Field(ge=1, strict=True)


class MonitorRevise(MonitorDisable):
    spec: MonitorSpec
