from __future__ import annotations

from datetime import datetime

from pydantic import field_validator

import gaia_validators as gv
from gaia_validators import MISSING, safe_enum_from_name

from ouranos.core.database.models.app import CalendarEventVisibility
from ouranos.core.validate.base import BaseModel


class EventCreationPayload(BaseModel):
    level: gv.WarningLevel = gv.WarningLevel.low
    visibility: CalendarEventVisibility = CalendarEventVisibility.users
    title: str
    description: str | None = None
    start_time: datetime
    end_time: datetime

    @field_validator("level", mode="before")
    def parse_level(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(gv.WarningLevel, value)
        return value

    @field_validator("visibility", mode="before")
    def parse_visibility(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(CalendarEventVisibility, value)
        return value

    @field_validator("start_time", "end_time", mode="before")
    def parse_datetime(cls, value):
        if isinstance(value, str):
            return datetime.fromisoformat(value)
        return value


class EventUpdatePayload(BaseModel):
    level: gv.WarningLevel | MISSING = MISSING
    visibility: CalendarEventVisibility | MISSING = MISSING
    title: str | MISSING = MISSING
    description: str | None | MISSING = MISSING
    start_time: datetime | MISSING = MISSING
    end_time: datetime | MISSING = MISSING

    @field_validator("level", mode="before")
    def parse_level(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(gv.WarningLevel, value)
        return value

    @field_validator("visibility", mode="before")
    def parse_visibility(cls, value):
        if isinstance(value, str):
            return safe_enum_from_name(CalendarEventVisibility, value)
        return value

    @field_validator("start_time", "end_time", mode="before")
    def parse_datetime(cls, value):
        if isinstance(value, str):
            return datetime.fromisoformat(value)
        return value


class EventInfo(BaseModel):
    id: int
    level: gv.WarningLevel
    visibility: CalendarEventVisibility
    title: str
    description: str | None
    start_time: datetime
    end_time: datetime
