from __future__ import annotations

from datetime import datetime, time
from typing import Annotated, Any, Optional

from pydantic import ConfigDict, Field, field_serializer, field_validator

import gaia_validators as gv
from gaia_validators import MISSING, safe_enum_from_name

from ouranos.core.database.models.gaia import (
    ActuatorState, Ecosystem, EnvironmentParameter, HardwareGroup, Measure,
    WeatherEvent)
from ouranos.core.validate.base import BaseModel
from ouranos.core.validate.utils import sqlalchemy_to_pydantic


# ---------------------------------------------------------------------------
#   Base ecosystem
# ---------------------------------------------------------------------------
class EcosystemCreationPayload(BaseModel):
    name: str
    status: bool = False
    management: int = 0
    nycthemeral_method: gv.NycthemeralSpanMethod = gv.NycthemeralSpanMethod.fixed
    nycthemeral_target: str | None = None
    day: time = time(8, 00)
    night: time = time(20, 00)
    lighting_method: gv.LightingMethod = gv.LightingMethod.fixed
    engine_uid: str

    @field_validator("nycthemeral_method", mode="before")
    def parse_nycthemeral_method(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(gv.NycthemeralSpanMethod, value)
        return value

    @field_validator("lighting_method", mode="before")
    def parse_lighting_method(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(gv.LightingMethod, value)
        return value

    @field_validator("day", "night", mode="before")
    def parse_time(cls, value):
        if isinstance(value, str):
            return time.fromisoformat(value)
        return value


class EcosystemBaseInfoUpdatePayload(BaseModel):
    name: str | MISSING = MISSING
    status: bool | MISSING = MISSING


EcosystemInfo: Any = sqlalchemy_to_pydantic(
    Ecosystem,
    base=BaseModel,
    exclude=["management"],
    extra_fields={
        "management_value": (int, Field(validation_alias="management")),
        "connected": (bool, ...),
        #"lighting_method": (Optional[gv.LightingMethod], ...),
    },
)


# ---------------------------------------------------------------------------
#   Ecosystem management
# ---------------------------------------------------------------------------
class EcosystemManagementUpdatePayload(BaseModel):
    sensors: bool | MISSING = MISSING
    light: bool | MISSING = MISSING
    climate: bool | MISSING = MISSING
    watering: bool | MISSING = MISSING
    health: bool | MISSING = MISSING
    alarms: bool | MISSING = MISSING
    pictures: bool | MISSING = MISSING
    database: bool | MISSING = MISSING


class ManagementInfo(BaseModel):
    name: str
    value: int


class _EcosystemManagementInfo(BaseModel):
    uid: str
    name: str
    actuators: bool = False
    ecosystem_data: bool = False
    environment_data: bool = False
    plants_data: bool = False
    recent_picture: bool = False


class EcosystemManagementInfo(gv.ManagementConfig, _EcosystemManagementInfo):
    pass


# ---------------------------------------------------------------------------
#   Ecosystem lighting
# ---------------------------------------------------------------------------
class _EcosystemLightInfo(BaseModel):
    uid: str
    name: str
    span: gv.NycthemeralSpanMethod
    lighting: gv.LightingMethod = Field(validation_alias="method")
    target: str | None
    day: time | None
    night: time | None

    @field_serializer("span", "lighting")
    def serialize_enums(self, value):
        return value.name


class EcosystemLightInfo(gv.LightingHours, _EcosystemLightInfo):
    model_config = ConfigDict(
        extra="ignore",
    )


class NycthemeralCycleUpdatePayload(BaseModel):
    span: gv.NycthemeralSpanMethod | MISSING = MISSING
    lighting: gv.LightingMethod | MISSING = MISSING
    target: str | None | MISSING = MISSING
    day: time | MISSING = MISSING
    night: time | MISSING = MISSING

    @field_validator("span", mode="before")
    def parse_span(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(gv.NycthemeralSpanMethod, value)
        return value

    @field_validator("lighting", mode="before")
    def parse_lighting(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(gv.LightingMethod, value)
        return value

    @field_validator("day", "night", mode="before")
    def parse_time(cls, value):
        if isinstance(value, str):
            return time.fromisoformat(value)
        return value


# ---------------------------------------------------------------------------
#   Ecosystem environment parameter
# ---------------------------------------------------------------------------
class EnvironmentParameterCreationPayload(gv.ClimateConfig):
    model_config = ConfigDict(
        extra="ignore",
    )


class EnvironmentParameterUpdatePayload(BaseModel):
    day: float | MISSING = MISSING
    night: float | MISSING = MISSING
    hysteresis: float | MISSING = MISSING
    alarm: float | None | MISSING = MISSING
    linked_actuator_group_decrease: gv.DefaultableField | MISSING = MISSING
    linked_actuator_group_increase: gv.DefaultableField | MISSING = MISSING
    linked_measure: str | None | MISSING = MISSING


_EnvironmentParameterInfo: Any = sqlalchemy_to_pydantic(
    EnvironmentParameter,
    base=BaseModel,
    exclude=[
        "ecosystem_uid",
        "linked_actuator_group_decrease_name",
        "linked_actuator_group_increase_name",
        "linked_measure_name",
    ],
    extra_fields={
        "uid": (str, Field(validation_alias="ecosystem_uid")),
        "linked_actuator_group_decrease": (
            Optional[str], Field(validation_alias="linked_actuator_group_decrease_name")),
        "linked_actuator_group_increase": (
            Optional[str], Field(validation_alias="linked_actuator_group_increase_name")),
        "linked_measure": (Optional[str], ...),
    },
)


class EnvironmentParameterInfo(_EnvironmentParameterInfo):
    @field_validator(
        "linked_actuator_group_increase", "linked_actuator_group_decrease",
        mode="before"
    )
    def parse_actuator_group(cls, value):
        if isinstance(value, HardwareGroup):
            return value.name
        return value

    @field_validator("linked_measure", mode="before")
    def parse_measure(cls, value):
        if isinstance(value, Measure):
            return value.name
        return value


class EcosystemEnvironmentParametersInfo(BaseModel):
    uid: str
    name: str
    environment_parameters: list[EnvironmentParameterInfo]


# ---------------------------------------------------------------------------
#   Ecosystem weather events
# ---------------------------------------------------------------------------
class WeatherEventCreationPayload(gv.WeatherConfig):
    model_config = ConfigDict(
        extra="ignore",
    )


class WeatherEventUpdatePayload(BaseModel):
    pattern: str | MISSING = MISSING
    duration: Annotated[float, Field(gt=0.0)] | MISSING = MISSING
    level: Annotated[float, Field(ge=0.0, le=100.0)] | MISSING = MISSING
    linked_actuator_group: gv.DefaultableField | MISSING = MISSING


WeatherEventInfo: Any = sqlalchemy_to_pydantic(
    WeatherEvent,
    base=BaseModel,
    exclude=[
        "ecosystem_uid",
        "linked_actuator_group_name"
    ],
    extra_fields={
        "uid": (str, Field(validation_alias="ecosystem_uid")),
        "linked_actuator_group": (
            Optional[str], Field(validation_alias="linked_actuator_group_name")),
    },
)


class EcosystemWeatherEventsInfo(BaseModel):
    uid: str
    name: str
    weather_events: list[WeatherEventInfo]


# ---------------------------------------------------------------------------
#   Ecosystem actuators
# ---------------------------------------------------------------------------
ActuatorStateInfo: Any = sqlalchemy_to_pydantic(
    ActuatorState,
    base=BaseModel,
    exclude=["ecosystem_uid"],
    extra_fields={
        "level": (Optional[float], ...),
    },
)


class EcosystemActuatorInfo(BaseModel):
    uid: str
    name: str
    actuators_state: list[ActuatorStateInfo]


class EcosystemActuatorRecords(BaseModel):
    uid: str
    name: str
    group: str
    span: tuple[datetime, datetime]
    values: list[tuple[datetime, bool, gv.ActuatorMode, bool, float | None]]
    order: tuple[str, str, str, str, str] = (
        "timestamp", "active", "mode", "status", "level")


class EcosystemTurnActuatorPayload(BaseModel):
    mode: gv.ActuatorModePayload = gv.ActuatorModePayload.automatic
    level: float = Field(default=100.0, ge=0.0, le=100.0)
    countdown: float = Field(default=0.0, ge=0.0)

    @field_validator("mode", mode="before")
    def parse_mode(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(gv.ActuatorModePayload, value)
        return value
