from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import sys
from typing import Any, Literal, Optional, Sequence, Self
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import (
    delete, insert, Select, select, Row, UniqueConstraint, update, UnaryExpression)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from sqlalchemy.sql.functions import max as sa_max

from dispatcher import AsyncDispatcher
import gaia_validators as gv

from ouranos import current_app, json
from ouranos.core.config.consts import ECOSYSTEM_TIMEOUT
from ouranos.core.database.models.abc import (
    ArchivableMixin, Base, CacheMixin, CRUDMixin, on_conflict_opt,
    query_keys_type, UpsertCRUDMixin)
from ouranos.core.database.models import caches
from ouranos.core.database.models.caching import (
    CachedCRUDMixin, cached, create_hashable_key, hash_get, hash_model_instance)
from ouranos.core.database.models.types import SQLIntEnum, UtcDateTime
from ouranos.core.database.models.utils import TIME_LIMITS, TimeWindow
from ouranos.core.utils import create_time_window

if sys.version_info < (3, 13):
    from typing_extensions import deprecated
else:
    from warnings import deprecated


RecentOrConnected = Literal["recent", "connected", "all"]

measure_order = (
    "temperature", "humidity", "light", "TVOC",
    "dew_point", "absolute_moisture", "moisture"
)


def try_uuid(potential_uuid: Any) -> Any:
    if isinstance(potential_uuid, UUID):
        return potential_uuid
    try:
        return UUID(potential_uuid)
    except ValueError:
        return potential_uuid


class InConfigMixin:
    in_config: Mapped[bool] = mapped_column(default=True)


class _Return:
    def __init__(self, return_value):
        self.return_value = return_value

    def __call__(self):
        return self.return_value


# ---------------------------------------------------------------------------
#   Ecosystems-related models, located in db_main and db_archive
# ---------------------------------------------------------------------------
class Engine(Base, CachedCRUDMixin, InConfigMixin):
    __tablename__ = "engines"
    _cache = caches.cache_engines

    uid: Mapped[str] = mapped_column(sa.String(length=32), primary_key=True)
    sid: Mapped[UUID] = mapped_column()
    registration_date: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    connection_date: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    address: Mapped[Optional[str]] = mapped_column(sa.String(length=16))
    last_seen: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())  # , onupdate=func.current_timestamp())

    # relationships
    ecosystems: Mapped[list[Ecosystem]] = relationship(back_populates="engine", lazy="selectin")
    places: Mapped[list[Place]] = relationship(back_populates="engine")

    def __repr__(self):
        return f"<Engine({self.uid}, last_seen={self.last_seen})>"

    @property
    def connected(self) -> bool:
        time_limit = datetime.now(timezone.utc) - timedelta(seconds=ECOSYSTEM_TIMEOUT)
        return self.last_seen >= time_limit

    @property
    def ecosystems_in_config(self) -> list[Ecosystem]:
        return [ecosystem for ecosystem in self.ecosystems if ecosystem.in_config]

    @classmethod
    async def get_by_id(
            cls,
            session: AsyncSession,
            /,
            engine_id: str | UUID,
    ) -> Self | None:
        if isinstance(engine_id, UUID):
            # Received an engine sid
            stmt = select(cls).where(cls.sid == engine_id)
        else:
            # Received an engine uid
            stmt = select(cls).where(cls.uid == engine_id)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    @classmethod
    async def get_multiple_by_id(
            cls,
            session: AsyncSession,
            /,
            engines_id: RecentOrConnected | list[str | UUID] | None = None,
            in_config: bool | None = True,
    ) -> Sequence[Self]:
        if not engines_id:
            engines_id = ["all"]
        if "recent" in engines_id:
            try:
                return caches.cache_engines_recent["recent"]
            except KeyError:
                time_limit = datetime.now(timezone.utc) - timedelta(hours=TIME_LIMITS.RECENT)
                stmt = (
                    select(cls)
                    .where(
                        (cls.last_seen >= time_limit)
                        & (cls.in_config == True)
                    )
                    .order_by(cls.last_seen.desc())
                )
                result = await session.execute(stmt)
                engines = result.scalars().all()
                caches.cache_engines_recent["recent"] = engines
                return engines
        elif "all" in engines_id:
            stmt = (
                select(cls)
                .order_by(cls.last_seen.desc())
            )
            if in_config is not None:
                stmt = stmt.where(cls.in_config == in_config)
            result = await session.execute(stmt)
            return result.scalars().all()
        elif "connected" in engines_id:
            time_limit = datetime.now(timezone.utc) - timedelta(seconds=ECOSYSTEM_TIMEOUT)
            stmt = (
                select(cls)
                .where(cls.last_seen >= time_limit)
                .order_by(cls.uid.asc())
            )
            if in_config is not None:
                stmt = stmt.where(cls.in_config == in_config)
            result = await session.execute(stmt)
            return result.scalars().all()
        # Check that all the list elements are of the same types as it can lead
        #  to issues on some backend
        engines_id = [try_uuid(engine_id) for engine_id in engines_id]
        lst_type = type(engines_id[0])
        if len(engines_id) > 1:
            if not all(isinstance(id_, lst_type) for id_ in engines_id[1:]):
                raise ValueError(
                    "All the elements should either be engines 'uid' or 'sid'")
        if lst_type is str:
            # Received an engine uid
            stmt = select(cls).where(cls.uid.in_(engines_id))
        else:
            # Received an engine sid
            stmt = select(cls).where(cls.sid.in_(engines_id))
        if in_config is not None:
            stmt = stmt.where(cls.in_config == in_config)
        stmt = stmt.order_by(cls.uid.asc())
        result = await session.execute(stmt)
        return result.scalars().all()

    async def get_crud_requests(self, session: AsyncSession) -> Sequence[CrudRequest]:
        response = await CrudRequest.get_for_engine(session, engine_uid=self.uid)
        return response


class Ecosystem(Base, CachedCRUDMixin, InConfigMixin):
    __tablename__ = "ecosystems"
    _cache = caches.cache_ecosystems

    uid: Mapped[str] = mapped_column(sa.String(length=8), primary_key=True)
    engine_uid: Mapped[str] = mapped_column(sa.String(length=32), sa.ForeignKey("engines.uid"))
    name: Mapped[str] = mapped_column(sa.String(length=32), default="_registering")
    status: Mapped[bool] = mapped_column(default=False)
    registration_date: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    connection_date: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    last_seen: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())  # , onupdate=func.current_timestamp())
    management: Mapped[int] = mapped_column(default=0)

    # relationships
    engine: Mapped[Engine] = relationship(back_populates="ecosystems", lazy="selectin")
    lighting: Mapped[NycthemeralCycle] = relationship(back_populates="ecosystem", uselist=False, lazy="selectin")
    chaos: Mapped[Chaos] = relationship(back_populates="ecosystem", uselist=False, lazy="selectin")
    climate_parameters: Mapped[list[ClimateParameter]] = relationship(back_populates="ecosystem")
    weathers: Mapped[list[WeatherEvent]] = relationship(back_populates="ecosystem")
    hardware: Mapped[list[Hardware]] = relationship(back_populates="ecosystem")
    plants: Mapped[list[Plant]] = relationship(back_populates="ecosystem")
    sensor_records: Mapped[list[SensorDataRecord]] = relationship(back_populates="ecosystem")
    actuator_records: Mapped[list[ActuatorRecord]] = relationship(back_populates="ecosystem")

    def __repr__(self):
        return (
            f"<Ecosystem({self.uid}, name={self.name}, status={self.status})>"
        )

    @property
    def ids(self) -> gv.EcosystemIDs:
        return gv.EcosystemIDs(self.uid, self.name)

    @property
    def connected(self) -> bool:
        time_limit = datetime.now(timezone.utc) - timedelta(seconds=ECOSYSTEM_TIMEOUT)
        return self.last_seen >= time_limit

    @property
    def management_dict(self):
        return {
            management.name: self.can_manage(management) for
            management in gv.ManagementFlags
        }

    @property
    def nycthemeral_span(self) -> gv.NycthemeralSpanMethod | None:
        try:
            return self.lighting.span
        except AttributeError:
            return None

    @property
    def lighting_method(self) -> gv.LightingMethod | None:
        try:
            return self.lighting.lighting
        except AttributeError:
            return None

    @classmethod
    async def get_by_id(
            cls,
            session: AsyncSession,
            /,
            ecosystem_id: str,
    ) -> Self | None:
        stmt = (
            select(cls)
            .where(
                (cls.uid == ecosystem_id)
                | (cls.name == ecosystem_id)
            )
        )
        result = await session.execute(stmt)
        return result.unique().scalar_one_or_none()

    @classmethod
    async def get_multiple_by_id(
            cls,
            session: AsyncSession,
            /,
            ecosystems_id: RecentOrConnected | list[str] | None = None,
            in_config: bool | None = True,
    ) -> Sequence[Self]:
        if not ecosystems_id:
            ecosystems_id = ["all"]
        if "recent" in ecosystems_id:
            try:
                return caches.cache_ecosystems_recent["recent"]
            except KeyError:
                time_limit = datetime.now(timezone.utc) - timedelta(hours=TIME_LIMITS.RECENT)
                stmt = (
                    select(cls)
                    .where(
                        (cls.last_seen >= time_limit)
                        & (cls.in_config == True)
                    )
                    .order_by(cls.status.desc(), cls.name.asc())
                )
                result = await session.execute(stmt)
                ecosystems = result.scalars().all()
                caches.cache_ecosystems_recent["recent"] = ecosystems
                return ecosystems
        elif "all" in ecosystems_id:
            stmt = (
                select(cls)
                .order_by(
                    cls.name.asc(),
                    cls.last_seen.desc()
                )
            )
            if in_config is not None:
                stmt = stmt.where(cls.in_config == in_config)
            result = await session.execute(stmt)
            return result.scalars().all()
        elif "connected" in ecosystems_id:
            time_limit = datetime.now(timezone.utc) - timedelta(seconds=ECOSYSTEM_TIMEOUT)
            stmt = (
                select(cls)
                .where(cls.last_seen >= time_limit)
                .order_by(cls.name.asc())
            )
            if in_config is not None:
                stmt = stmt.where(cls.in_config == in_config)
            result = await session.execute(stmt)
            return result.scalars().all()
        stmt = (
            select(cls)
            .where(
                (cls.uid.in_(ecosystems_id))
                | (cls.name.in_(ecosystems_id))
            )
            .order_by(cls.last_seen.desc(), cls.name.asc())
        )
        if in_config is not None:
            stmt = stmt.where(cls.in_config == in_config)
        result = await session.execute(stmt)
        return result.scalars().all()

    def can_manage(self, mng: gv.ManagementFlags) -> bool:
        return self.management & mng.value == mng.value

    def add_management(self, mng: gv.ManagementFlags) -> None:
        if not self.can_manage(mng):
            self.management += mng.value

    def remove_management(self, mng: gv.ManagementFlags) -> None:
        if self.can_manage(mng):
            self.management -= mng.value

    def reset_managements(self):
        self.management = 0

    @classmethod
    @cached(caches.cache_ecosystems_has_recent_data, key_hasher=hash_get)
    async def check_if_recent_sensor_data(
            cls,
            session: AsyncSession,
            /,
            uid: str,
            level: gv.HardwareLevel,
    ) -> bool:
        time_limit = datetime.now(timezone.utc) - timedelta(hours=TIME_LIMITS.SENSORS)
        stmt = (
            select(Hardware)
            .where(
                Hardware.ecosystem_uid == uid,
                Hardware.type.in_([gv.HardwareType.sensor, gv.HardwareType.camera]),
                Hardware.level == level,
                Hardware.last_log >= time_limit,
            )
            .limit(1)
        )
        result = await session.execute(stmt)
        return bool(result.one_or_none())

    async def has_recent_sensor_data(
            self,
            session: AsyncSession,
            /,
            level: gv.HardwareLevel,
    ) -> bool:
        result = await Ecosystem.check_if_recent_sensor_data(
            session, uid=self.uid, level=level)
        return result

    @classmethod
    @cached(caches.cache_ecosystems_has_active_actuator, key_hasher=hash_get)
    async def check_if_active_actuator(
            cls,
            session: AsyncSession,
            /,
            uid: str,
            actuator_group: str | None = None,
    ) -> bool:
        stmt = (
            select(ActuatorState)
            .where(
                ActuatorState.ecosystem_uid == uid,
                ActuatorState.active == True,
            )
            .limit(1)
        )
        if actuator_group:
            stmt = (
                stmt
                .where(ActuatorState.group == actuator_group)
            )
        result = await session.execute(stmt)
        return bool(result.one_or_none())

    async def has_active_actuator(
            self,
            session: AsyncSession,
            /,
            actuator_group: str | None = None,
    ) -> bool:
        result = await Ecosystem.check_if_active_actuator(
            session, uid=self.uid, actuator_group=actuator_group)
        return result

    @classmethod
    @cached(caches.cache_ecosystems_has_recent_picture, key_hasher=hash_get)
    async def check_if_recent_picture(
            cls,
            session: AsyncSession,
            /,
            uid: str,
    ) -> bool:
        time_limit = datetime.now(timezone.utc) - timedelta(hours=TIME_LIMITS.SENSORS)
        stmt = (
            select(CameraPicture)
            .where(
                CameraPicture.ecosystem_uid == uid,
                CameraPicture.timestamp >= time_limit,
            )
            .limit(1)
        )
        result = await session.execute(stmt)
        return bool(result.one_or_none())

    async def has_recent_picture(
            self,
            session: AsyncSession,
    ) -> bool:
        result = await Ecosystem.check_if_recent_picture(session, uid=self.uid)
        return result

    async def get_functionalities(self, session: AsyncSession) -> dict:
        return {
            "uid": self.uid,
            "name": self.name,
            **self.management_dict,
            "actuators": await self.has_active_actuator(session),
            "ecosystem_data": await self.has_recent_sensor_data(
                session, level=gv.HardwareLevel.ecosystem),
            "environment_data": await self.has_recent_sensor_data(
                session, level=gv.HardwareLevel.environment),
            "plants_data": await self.has_recent_sensor_data(
                session, level=gv.HardwareLevel.plants),
            "recent_picture": await self.has_recent_picture(session),
        }

    async def get_hardware(
            self,
            session: AsyncSession,
            /,
            hardware_type: gv.HardwareType | list[gv.HardwareType] | None = None,
            in_config: bool | None = None,
    ) -> Sequence[Hardware]:
        return await Hardware.get_multiple(
            session, ecosystem_uid=self.uid, type=hardware_type,
            in_config=in_config)

    @cached(caches.cache_sensors_data_skeleton, key_hasher=hash_model_instance)
    async def get_sensors_data_skeleton(
            self,
            session: AsyncSession,
            *,
            time_window: TimeWindow,
            level: gv.HardwareLevel | list[gv.HardwareLevel] | None = None,
    ) -> dict:
        level = level or [i for i in gv.HardwareLevel]
        # TODO: use StmtModifier
        sensors = await Sensor.get_multiple(
            session, time_window=time_window, ecosystem_uid=self.uid, level=level)  # ty: ignore[invalid-argument-type]
        sensors_by_measure: dict[str, list[dict[str, str | None]]] = {}
        for sensor in sensors:
            for measure in sensor.measures:
                sensor_summary: dict[str, str | None] = {
                    "uid": sensor.uid,
                    "name": sensor.name,
                    "unit": measure.unit,
                }
                try:
                    sensors_by_measure[measure.name].append(sensor_summary)
                except KeyError:
                    sensors_by_measure[measure.name] = [sensor_summary]
        skeleton = []
        # Add common measures first
        for measure_name in measure_order:
            sensors_summary = sensors_by_measure.pop(measure_name, None)
            if sensors_summary:
                skeleton.append({
                    "measure": measure_name,
                    "units": list({sensor["unit"] for sensor in sensors_summary}),
                    "sensors": sensors_summary,
                })
        # Add less common measures afterwards
        for measure_name, sensors_summary in sensors_by_measure.items():
            skeleton.append({
                "measure": measure_name,
                "units": list({sensor["unit"] for sensor in sensors_summary}),
                "sensors": sensors_summary,
            })
        return {
            "uid": self.uid,
            "name": self.name,
            "level": level,
            "span": (time_window.start, time_window.end),
            "sensors_skeleton": skeleton,
        }

    async def get_current_data(self, session: AsyncSession) -> Sequence[SensorDataCache]:
        return await SensorDataCache.get_recent(session, ecosystem_uid=self.uid)

    async def get_actuator_state(
            self,
            session: AsyncSession,
            actuator_group: str,
    ) -> ActuatorState:
        stmt = (
            select(ActuatorState)
            .where(
                (ActuatorState.ecosystem_uid == self.uid)
                & (ActuatorState.group == actuator_group)
            )
        )
        result = await session.execute(stmt)
        actuator_state = result.scalars().one()
        return actuator_state

    async def get_actuators_state(
            self,
            session: AsyncSession,
    ) -> Sequence[ActuatorState]:
        stmt = (
            select(ActuatorState)
            .where(ActuatorState.ecosystem_uid == self.uid)
        )
        result = await session.execute(stmt)
        actuators_state = result.scalars().all()
        return actuators_state

    async def get_timed_values(
            self,
            session: AsyncSession,
            actuator_group: str,
            time_window: TimeWindow,
    ) -> Sequence[Row[datetime, bool, gv.ActuatorMode, bool, float | None]]:
        return await ActuatorRecord.get_timed_values(
            session, ecosystem_uid=self.uid, actuator_group=actuator_group,
            time_window=time_window)

    async def turn_actuator(
            self,
            dispatcher: AsyncDispatcher,
            group: str,
            mode: gv.ActuatorModePayload = gv.ActuatorModePayload.automatic,
            countdown: float = 0.0,
    ) -> bool:
        """Request the aggregator to turn an actuator.

        :return: `False` if the message broker can't be reached.
        """
        data: gv.TurnActuatorPayloadDict = {
            "ecosystem_uid": self.uid,
            "actuator": gv.HardwareType.actuator,
            "group": group,
            "mode": mode,
            "countdown": countdown
        }
        return await dispatcher.emit(
            event="turn_actuator", data=data, namespace="aggregator-internal")  # ty: ignore[invalid-argument-type]  # TypedDict vs dict

    @deprecated("Use `Ecosystem.turn_actuator(group='light')` instead")
    async def turn_light(
            self,
            dispatcher: AsyncDispatcher,
            mode: gv.ActuatorModePayload = gv.ActuatorModePayload.automatic,
            countdown: float = 0.0,
    ) -> None:
        await self.turn_actuator(
            dispatcher=dispatcher, group="light", mode=mode, countdown=countdown)


class ActuatorState(Base, UpsertCRUDMixin):
    __tablename__ = "actuator_states"
    __table_args__ = (
        UniqueConstraint(
            "ecosystem_uid", "group",
            name="uq_actuator_states_ecosystem_uid"
        ),
        # Dual foreign key constraint
        sa.ForeignKeyConstraint(
            ["ecosystem_uid", "group"],
            ["hardware_groups.ecosystem_uid", "hardware_groups.name"],
            name="fk_actuator_states_hardware_groups",
        ),
    )

    ecosystem_uid: Mapped[str] = mapped_column(sa.String(length=8), primary_key=True)
    group: Mapped[str] = mapped_column(sa.String(length=32), primary_key=True)
    active: Mapped[bool] = mapped_column(default=False)
    mode: Mapped[gv.ActuatorMode] = mapped_column(default=gv.ActuatorMode.automatic)
    status: Mapped[bool] = mapped_column(default=False)
    level: Mapped[Optional[float]] = mapped_column(sa.Float(precision=2), default=None)

    def __repr__(self):
        return (
            f"<ActuatorState({self.ecosystem_uid}, group={self.group}, active={self.active})>"
        )

    @classmethod
    async def delete_unused(cls, session: AsyncSession, /, ecosystem_uid: str) -> None:
        """Delete the states of the groups no in-config actuator of the
        ecosystem belongs to anymore.

        Groups are shared between hardware, so look at all the ecosystem's
        actuators. Call it once the ecosystem's hardware and their `in_config`
        flags are up to date.
        """
        still_used = (
            select(AssociationHardwareGroup.group_name)
            .join(Hardware, Hardware.uid == AssociationHardwareGroup.hardware_uid)
            .where(AssociationHardwareGroup.ecosystem_uid == ecosystem_uid)
            .where(Hardware.in_config == True)
            .where(Hardware.type.in_(_ACTUATOR_TYPES))
        )
        stmt = (
            delete(cls)
            .where(cls.ecosystem_uid == ecosystem_uid)
            # Must be kept separate or it won't compile properly
            .where(cls.group.not_in(still_used))
        )
        await session.execute(stmt)


class Place(Base, UpsertCRUDMixin):
    _lookup_keys = ["engine_uid", "name"]
    __tablename__ = "places"
    __table_args__ = (
        UniqueConstraint(
            "engine_uid", "name",
            name="uq_places_engine_uid"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)  # Use this as PK as it eases linking with Lighting
    engine_uid: Mapped[str] = mapped_column(sa.ForeignKey("engines.uid"))
    name: Mapped[str] = mapped_column(sa.String(length=32))
    longitude: Mapped[float] = mapped_column()
    latitude: Mapped[float] = mapped_column()

    # relationships
    lightings: Mapped[list[NycthemeralCycle]] = relationship(back_populates="target")
    engine: Mapped[Engine] = relationship(back_populates="places")

    def __repr__(self) -> str:
        return (
            f"<Place({self.name}, coordinates=({self.longitude}, {self.latitude}))>"
        )


class NycthemeralCycle(Base, UpsertCRUDMixin):
    __tablename__ = "nycthemeral_cycles"

    ecosystem_uid: Mapped[str] = mapped_column(sa.ForeignKey("ecosystems.uid"), primary_key=True)
    span: Mapped[gv.NycthemeralSpanMethod] = mapped_column(default=gv.NycthemeralSpanMethod.fixed)
    lighting: Mapped[gv.LightingMethod] = mapped_column(default=gv.LightingMethod.fixed)
    target_id: Mapped[Optional[int]] = mapped_column(sa.ForeignKey("places.id"))
    day: Mapped[time] = mapped_column(default=time(8, 00))
    night: Mapped[time] = mapped_column(default=time(20, 00))
    morning_start: Mapped[Optional[time]] = mapped_column()
    morning_end: Mapped[Optional[time]] = mapped_column()
    evening_start: Mapped[Optional[time]] = mapped_column()
    evening_end: Mapped[Optional[time]] = mapped_column()

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(back_populates="lighting")
    target: Mapped[Optional[Place]] = relationship(back_populates="lightings", uselist=False, lazy="selectin")

    def __repr__(self) -> str:
        return (
            f"<NycthemeralCycle({self.ecosystem_uid}, span={self.span}, "
            f"lighting={self.lighting})>"
        )


class Chaos(Base, UpsertCRUDMixin):
    __tablename__ = "chaos"

    ecosystem_uid: Mapped[str] = mapped_column(sa.ForeignKey("ecosystems.uid"), primary_key=True)
    frequency: Mapped[int] = mapped_column()
    duration: Mapped[int] = mapped_column()
    intensity: Mapped[float] = mapped_column(sa.Float(precision=1))
    beginning: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)
    end: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(back_populates="chaos")

    def __repr__(self) -> str:
        return (
            f"<Chaos({self.ecosystem_uid}, frequency={self.frequency}, "
            f"duration={self.duration}, intensity={self.intensity})>"
        )

class ClimateParameter(Base, UpsertCRUDMixin):
    __tablename__ = "environment_parameters"
    __table_args__ = (
        UniqueConstraint(
            "ecosystem_uid", "parameter",
            name="uq_environment_parameters_ecosystem_uid"
        ),
        # Dual foreign key constraints
        sa.ForeignKeyConstraint(
            ["ecosystem_uid", "linked_actuator_group_increase_name"],
            ["hardware_groups.ecosystem_uid", "hardware_groups.name"],
            name="fk_environment_parameters_increase_hardware_groups",
        ),
        sa.ForeignKeyConstraint(
            ["ecosystem_uid", "linked_actuator_group_decrease_name"],
            ["hardware_groups.ecosystem_uid", "hardware_groups.name"],
            name="fk_environment_parameters_decrease_hardware_groups",
        ),
    )

    ecosystem_uid: Mapped[str] = mapped_column(
        sa.String(length=8), sa.ForeignKey("ecosystems.uid"), primary_key=True)
    parameter: Mapped[gv.ClimateParameter] = mapped_column(sa.String(length=24), primary_key=True)
    day: Mapped[float] = mapped_column(sa.Float(precision=2))
    night: Mapped[float] = mapped_column(sa.Float(precision=2))
    hysteresis: Mapped[float] = mapped_column(sa.Float(precision=2), default=0.0)
    alarm: Mapped[Optional[float]] = mapped_column(sa.Float(precision=2), default=None)
    linked_actuator_group_increase_name: Mapped[Optional[str]] = mapped_column(sa.String(length=32))
    linked_actuator_group_decrease_name: Mapped[Optional[str]] = mapped_column(sa.String(length=32))
    linked_measure_name: Mapped[Optional[str]] = mapped_column(sa.String(length=32), sa.ForeignKey("measures.name"))

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(
        back_populates="climate_parameters", lazy="selectin")
    linked_actuator_group_increase: Mapped[Optional[HardwareGroup]] = relationship(
        lazy="selectin", viewonly=True, back_populates="climate_parameter_increase",
        foreign_keys=[ecosystem_uid, linked_actuator_group_increase_name])
    linked_actuator_group_decrease: Mapped[Optional[HardwareGroup]] = relationship(
        lazy="selectin", viewonly=True, back_populates="climate_parameter_decrease",
        foreign_keys=[ecosystem_uid, linked_actuator_group_decrease_name])
    linked_measure: Mapped[Optional[Measure]] = relationship(
        back_populates="climate_parameters", lazy="selectin")

    def __repr__(self) -> str:
        return (
            f"<ClimateParameter({self.ecosystem_uid}, parameter={self.parameter}, "
            f"day={self.day}, night={self.night}, hysteresis={self.hysteresis})>"
        )

    @classmethod
    async def _link_measure(
            cls,
            session: AsyncSession,
            /,
            values: gv.ClimateConfigDict,
    ) -> gv.ClimateConfigDict:
        linked_measure_name: gv.DefaultableField | gv.MISSING = \
            values.pop("linked_measure", gv.MISSING)
        if linked_measure_name is gv.MISSING:
            return values
        # Gaia injects a value instead of `gv.DEFAULT`
        assert not isinstance(linked_measure_name, gv.DefaultValue)
        if linked_measure_name is not None:
            await Measure.create(
                session, name=linked_measure_name, _on_conflict_do="nothing")
        values["linked_measure_name"] = linked_measure_name  # ty: ignore[invalid-typed-dict-key]
        return values

    @classmethod
    async def _link_actuator_group(
            cls,
            session: AsyncSession,
            /,
            ecosystem_uid: str,
            values: gv.ClimateConfigDict,
    ) -> gv.ClimateConfigDict:
        # Replace each `linked_actuator_group_{direction}` present by its
        #  `..._name` column, leave the absent ones untouched
        for payload_key, key in (
                ("linked_actuator_group_increase", "linked_actuator_group_increase_name"),
                ("linked_actuator_group_decrease", "linked_actuator_group_decrease_name"),
        ):
            actuator_group_name = values.pop(payload_key, gv.MISSING)
            if actuator_group_name is gv.MISSING:
                continue
            if actuator_group_name is not None:
                await HardwareGroup.create(
                    session, ecosystem_uid=ecosystem_uid, name=actuator_group_name,
                    _on_conflict_do="nothing")
            values[key] = actuator_group_name  # ty: ignore[invalid-typed-dict-key]
        return values

    @classmethod
    async def create(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: gv.ClimateConfigDict | None = None,
            _on_conflict_do: on_conflict_opt = None,
            *,
            ecosystem_uid: str,
            parameter: gv.ClimateParameter,
    ) -> None:
        if values is None:
            raise ValueError("values cannot be None")
        values = await cls._link_measure(session, values)
        values = await cls._link_actuator_group(
            session, ecosystem_uid, values)
        await super().create(
            session, values=values, _on_conflict_do=_on_conflict_do,
            ecosystem_uid=ecosystem_uid, parameter=parameter)

    @classmethod
    async def update(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: gv.ClimateConfigDict,
            *,
            ecosystem_uid: str,
            parameter: gv.ClimateParameter,
    ) -> None:
        # Link measure and actuators
        values = await cls._link_measure(session, values)
        values = await cls._link_actuator_group(session, ecosystem_uid, values)
        await super().update(
            session, ecosystem_uid=ecosystem_uid, parameter=parameter, values=values)


class WeatherEvent(Base, UpsertCRUDMixin):
    __tablename__ = "weather_events"
    __table_args__ = (
        UniqueConstraint(
            "ecosystem_uid", "parameter",
            name="uq_weather_events_ecosystem_uid"
        ),
        # Dual foreign key constraint
        sa.ForeignKeyConstraint(
            ["ecosystem_uid", "linked_actuator_group_name"],
            ["hardware_groups.ecosystem_uid", "hardware_groups.name"],
            name="fk_weather_events_actuator_hardware_groups",
        ),
    )

    ecosystem_uid: Mapped[str] = mapped_column(
        sa.String(length=8), sa.ForeignKey("ecosystems.uid"), primary_key=True)
    parameter: Mapped[gv.WeatherParameter] = mapped_column(sa.String(length=24), primary_key=True)
    pattern: Mapped[str] = mapped_column(sa.String(length=24))
    duration: Mapped[float] = mapped_column(sa.Float(precision=2))
    level: Mapped[float] = mapped_column(sa.Float(precision=2))
    linked_actuator_group_name: Mapped[Optional[str]] = mapped_column(sa.String(length=32))

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(back_populates="weathers", lazy="selectin")
    linked_actuator_group: Mapped[Optional[HardwareGroup]] = relationship(
        lazy="selectin", viewonly=True, back_populates="weather_parameter",
        foreign_keys=[ecosystem_uid, linked_actuator_group_name])

    def __repr__(self) -> str:
        return (
            f"<WeatherEvent({self.ecosystem_uid}, parameter={self.parameter}, "
            f"pattern={self.pattern}, linked_actuator={self.linked_actuator_group_name})>"
        )

    @classmethod
    async def _link_actuator_group(
            cls,
            session: AsyncSession,
            /,
            ecosystem_uid: str,
            values: gv.WeatherConfigDict,
    ) -> gv.WeatherConfigDict:
        linked_actuator_group = values.pop("linked_actuator_group", gv.MISSING)
        if linked_actuator_group is gv.MISSING:
            return values
        if linked_actuator_group is not None:
            await HardwareGroup.create(
                session, ecosystem_uid=ecosystem_uid, name=linked_actuator_group,
                _on_conflict_do="nothing")
        values["linked_actuator_group_name"] = linked_actuator_group  # ty: ignore[invalid-typed-dict-key]
        return values

    @classmethod
    async def create(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: gv.WeatherConfigDict | None = None,
            _on_conflict_do: on_conflict_opt = None,
            *,
            ecosystem_uid: str,
            parameter: gv.WeatherParameter,
    ) -> None:
        if values is None:
            raise ValueError("values cannot be None")
        # Replace `linked_actuator_group` by its `linked_actuator_group_name` column
        values = await cls._link_actuator_group(
            session, ecosystem_uid=ecosystem_uid, values=values)
        await super().create(
            session, values=values, _on_conflict_do=_on_conflict_do,
            ecosystem_uid=ecosystem_uid, parameter=parameter)

    @classmethod
    async def update(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: gv.WeatherConfigDict,
            *,
            ecosystem_uid: str,
            parameter: gv.WeatherParameter,
    ) -> None:
        # Replace `linked_actuator_group`, if present, by its `linked_actuator_group_name` column
        values = await cls._link_actuator_group(
            session, ecosystem_uid=ecosystem_uid, values=values)
        await super().update(
            session, ecosystem_uid=ecosystem_uid, parameter=parameter, values=values)


class AssociationHardwareGroup(Base, UpsertCRUDMixin):
    __tablename__ = "association_hardware_groups"
    __table_args__ = (
        UniqueConstraint(
            "ecosystem_uid", "hardware_uid", "group_name",
            name="uq_ecosystem_uid_hardware_uid_group_name",
        ),
        sa.ForeignKeyConstraint(
            ["ecosystem_uid", "group_name"],
            ["hardware_groups.ecosystem_uid", "hardware_groups.name"],
            name="fk_association_hardware_groups_hardware_groups",
        ),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    ecosystem_uid: Mapped[str] = mapped_column(sa.String(length=8), sa.ForeignKey("ecosystems.uid"))
    hardware_uid: Mapped[str] = mapped_column(sa.String(length=16), sa.ForeignKey("hardware.uid"))
    group_name: Mapped[str] = mapped_column(sa.String(length=32))


class AssociationHardwareMeasure(Base, UpsertCRUDMixin):
    __tablename__ = "association_hardware_measures"
    __table_args__ = (
        UniqueConstraint(
            "hardware_uid", "measure_id",
            name="uq_hardware_uid_measure_id",
        ),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    hardware_uid: Mapped[str] = mapped_column(sa.String(length=16), sa.ForeignKey("hardware.uid"))
    measure_id: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("measures.id"))


class AssociationHardwarePlant(Base, UpsertCRUDMixin):
    __tablename__ = "association_hardware_plants"
    __table_args__ = (
        UniqueConstraint(
            "hardware_uid", "plant_uid",
            name="uq_hardware_uid_plant_uid",
        ),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    hardware_uid: Mapped[str] = mapped_column(sa.String(length=16), sa.ForeignKey("hardware.uid"))
    plant_uid: Mapped[str] = mapped_column(sa.String(length=16), sa.ForeignKey("plants.uid"))


# Need to loop through all the members so that composite types are also registered
_ACTUATOR_TYPES = [
    hardware_type for hardware_type in gv.HardwareType.__members__.values()
    if hardware_type in gv.HardwareType.actuator
]


class Hardware(Base, CachedCRUDMixin, InConfigMixin):
    __tablename__ = "hardware"
    _cache = caches.cache_hardware
    __table_args__ = (
        sa.Index(
            "idx_sensors_type",
            "type", "level"
        ),
    )

    uid: Mapped[str] = mapped_column(sa.String(length=16), primary_key=True)
    ecosystem_uid: Mapped[str] = mapped_column(
        sa.String(length=8), sa.ForeignKey("ecosystems.uid"))
    name: Mapped[str] = mapped_column(sa.String(length=32))
    active: Mapped[bool] = mapped_column(default=True)
    level: Mapped[gv.HardwareLevel] = mapped_column()
    address: Mapped[str] = mapped_column(sa.String(length=32))
    type: Mapped[gv.HardwareType] = mapped_column()
    model: Mapped[str] = mapped_column(sa.String(length=32))
    last_log: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(back_populates="hardware")
    groups: Mapped[list[HardwareGroup]] = relationship(
        lazy="selectin", back_populates="hardware", secondary=AssociationHardwareGroup.__table__)
    measures: Mapped[list[Measure]] = relationship(
        back_populates="hardware", secondary=AssociationHardwareMeasure.__table__, lazy="selectin")
    plants: Mapped[list[Plant]] = relationship(
        back_populates="hardware", secondary=AssociationHardwarePlant.__table__, lazy="selectin")
    sensor_records: Mapped[list[SensorDataRecord]] = relationship(
        back_populates="sensor")

    def __repr__(self) -> str:
        return (
            f"<Hardware({self.uid}, name={self.name}, "
            f"ecosystem_uid={self.ecosystem_uid})>"
        )

    async def attach_measures(
            self,
            session: AsyncSession,
            measures: list[gv.Measure] | list[gv.MeasureDict],
    ) -> None:
        # Accumulator for measures to attach
        measures_to_attach: list[int] = []
        for m in measures:
            if hasattr(m, "model_dump"):
                m = m.model_dump()  # ty: ignore[not-callable]
            m: gv.MeasureDict
            measure = await Measure.get_or_create(
                session, name=m["name"], values={"unit": m["unit"]})
            # We need to update the measure if it was registered through a "climate" event
            if measure.unit != m["unit"]:
                await Measure.update(session, name=m["name"], values={"unit": m["unit"]})
                measure = await Measure.get(session, name=m["name"])
            measures_to_attach.append(measure.id)
        # Link the new measures
        if measures_to_attach:
            await AssociationHardwareMeasure.create_multiple(
                session,
                values=[{
                    "hardware_uid": self.uid,
                    "measure_id": measure_id,
                } for measure_id in measures_to_attach],
                _on_conflict_do="nothing",
            )

        # Unlink the measures not linked anymore
        stmt = (
            delete(AssociationHardwareMeasure)
            .where(AssociationHardwareMeasure.hardware_uid == self.uid)
            # Must be kept separate or it won't compile properly
            .where(AssociationHardwareMeasure.measure_id.not_in(measures_to_attach))
        )
        await session.execute(stmt)

    async def attach_groups(
            self,
            session: AsyncSession,
            groups_name: set[str],
    ) -> None:
        if "__type__" in groups_name:
            raise ValueError("__type__ is not a valid group name")
        # Link the new groups
        if groups_name:
            await HardwareGroup.create_multiple(
                session,
                values=[{
                    "ecosystem_uid": self.ecosystem_uid,
                    "name": group_name,
                } for group_name in groups_name],
                _on_conflict_do="nothing")
            await AssociationHardwareGroup.create_multiple(
                session,
                values=[{
                    "ecosystem_uid": self.ecosystem_uid,
                    "hardware_uid": self.uid,
                    "group_name": group_name,
                } for group_name in groups_name],
                _on_conflict_do="nothing",
            )
            # Create the required actuator state if the hardware is an actuator
            if self.type in gv.HardwareType.actuator:
                await ActuatorState.create_multiple(
                    session,
                    values=[{
                        "ecosystem_uid": self.ecosystem_uid,
                        "group": group_name,
                    } for group_name in groups_name],
                    _on_conflict_do="nothing",
                )
        # Unlink the groups not linked anymore
        stmt = (
            delete(AssociationHardwareGroup)
            .where(
                (AssociationHardwareGroup.ecosystem_uid == self.ecosystem_uid)
                & (AssociationHardwareGroup.hardware_uid == self.uid)
            )
            # Must be kept separate or it won't compile properly
            .where(AssociationHardwareGroup.group_name.not_in(groups_name))
        )
        await session.execute(stmt)

    @classmethod
    async def create(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: gv.HardwareConfigDict | None = None,
            _on_conflict_do: on_conflict_opt = None,
            *,
            uid: str,
    ) -> None:
        if values is None:
            raise ValueError("values cannot be None")
        measures: list[gv.Measure] | list[gv.MeasureDict] | None = values.pop("measures", None)
        groups: list[str] | None = values.pop("groups", None)
        values.pop("plants", None)
        await super().create(
            session, values=values, _on_conflict_do=_on_conflict_do, uid=uid)
        if measures is not None or groups is not None:
            hardware = await cls.get(session, uid=uid)
            assert hardware is not None
            if measures is not None:
                await hardware.attach_measures(session, measures)
            if groups is not None:
                await hardware.attach_groups(session, set(groups))
            # Clear cache as measures and/or groups have been added
            hash_key = create_hashable_key(uid=uid)
            cls._cache.pop(hash_key, None)

    @classmethod
    async def update(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: dict,
            *,
            uid: str,
    ) -> None:
        measures: list[gv.Measure] | list[gv.MeasureDict] | None = values.pop("measures", None)
        groups: list[str] | None = values.pop("groups", None)
        values.pop("plants", None)
        await super().update(session, uid=uid, values=values)
        if measures is not None or groups is not None:
            hardware = await cls.get(session, uid=uid)
            assert hardware is not None
            if measures is not None:
                await hardware.attach_measures(session, measures)
            if groups is not None:
                await hardware.attach_groups(session, set(groups))
            # Clear cache as measures and/or groups have been added
            hash_key = create_hashable_key(uid=uid)
            cls._cache.pop(hash_key, None)

    @staticmethod
    def get_models_available() -> list[str]:
        # TODO based on gaia / gaia-validators
        return []


class Sensor(Hardware):
    """Virtual Model class to handle Sensors, a specific type of hardware.

    Sensors creation, update and deletion are handled by the class `Hardware`
    """

    @classmethod
    def _generate_get_query(
            cls,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Select:
        lookup_keys["type"] = [gv.HardwareType.sensor, gv.HardwareType.camera]
        time_window: TimeWindow = lookup_keys.pop("time_window", None)  # ty: ignore[invalid-assignment]
        stmt = super()._generate_get_query(offset, limit, order_by, **lookup_keys)
        if time_window:
            exists_stmt = (
                select(1)
                .where(SensorDataRecord.sensor_uid == Hardware.uid)
            )
            exists_stmt = time_window.modify_stmt(exists_stmt, SensorDataRecord.timestamp)
            stmt = stmt.where(exists_stmt.exists())
        return stmt

    @classmethod
    async def get(
            cls,
            session: AsyncSession,
            /,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Self | None:
        stmt = cls._generate_get_query(offset, limit, order_by, **lookup_keys)
        result = await session.execute(stmt)
        return result.unique().scalar_one_or_none()

    @classmethod
    async def get_multiple(
            cls,
            session: AsyncSession,
            /,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Sequence[Self]:
        stmt = cls._generate_get_query(offset, limit, order_by, **lookup_keys)
        result = await session.execute(stmt)
        return result.unique().scalars().all()

    async def get_current_data(
            self,
            session: AsyncSession,
            measure: str,
    ) -> dict | None:
        measure_obj: Measure | None = None
        for m in self.measures:
            if m.name == measure:
                measure_obj = m
                break
        if measure_obj is None:
            return None
        return {
            "measure": measure_obj.name,
            "unit": measure_obj.unit,
            "values": await SensorDataCache.get_recent_timed_values(
                session, self.uid, measure_obj.name),
        }

    async def get_historic_data(
            self,
            session: AsyncSession,
            measure: str,
            time_window: TimeWindow | None = None,
    ) -> dict | None:
        measure_obj: Measure | None = None
        for m in self.measures:
            if m.name == measure:
                measure_obj = m
                break
        if measure_obj is None:
            return None
        if time_window is None:
            time_window = create_time_window()
        return {
            "measure": measure_obj.name,
            "unit": measure_obj.unit,
            "span": (time_window.start, time_window.end),
            "values": await SensorDataRecord.get_timed_values(
                session, sensor_uid=self.uid, measure_name=measure_obj.name,
                time_window=time_window),
        }

    @staticmethod
    async def create_records(
            session: AsyncSession,
            values: dict | list[dict],
    ) -> None:
        await SensorDataRecord.create_multiple(session, values)


class Actuator(Hardware):
    """Virtual Model class to handle Actuators, a specific type of hardware.

    Actuators creation, update and deletion are handled by the class `Hardware`
    """

    @classmethod
    def _generate_get_query(
            cls,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Select:
        hardware_type: gv.HardwareType | None = lookup_keys.get("type", None)  # ty: ignore[invalid-assignment]
        if hardware_type:
            assert not hardware_type & gv.HardwareType.sensor
        time_window: TimeWindow = lookup_keys.pop("time_window", None)  # ty: ignore[invalid-assignment]
        stmt = super()._generate_get_query(offset, limit, order_by, **lookup_keys)
        if time_window:
            pass
            # TODO: fix as ActuatorRecord doesn't have any actuator
            #stmt = stmt.join(ActuatorRecord.actuator)
            #stmt = time_window.modify_stmt(stmt, ActuatorRecord.timestamp)
            #stmt = stmt.distinct()
        return stmt

    @classmethod
    async def get(
            cls,
            session: AsyncSession,
            /,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Self | None:
        stmt = cls._generate_get_query(offset, limit, order_by, **lookup_keys)
        result = await session.execute(stmt)
        return result.unique().scalar_one_or_none()

    @classmethod
    async def get_multiple(
            cls,
            session: AsyncSession,
            /,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Sequence[Self]:
        stmt = cls._generate_get_query(offset, limit, order_by, **lookup_keys)
        result = await session.execute(stmt)
        return result.unique().scalars().all()


class HardwareGroup(Base, CachedCRUDMixin):
    __tablename__ = "hardware_groups"
    _lookup_keys = ["ecosystem_uid", "name"]
    _cache = caches.cache_hardware_groups

    ecosystem_uid: Mapped[str] = mapped_column(sa.String(length=8), sa.ForeignKey("ecosystems.uid"), primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(length=32), primary_key=True)

    # relationships
    hardware: Mapped[list[Hardware]] = relationship(
        "Hardware", back_populates="groups", secondary=AssociationHardwareGroup.__table__)
    climate_parameter_increase: Mapped[list[ClimateParameter]] = relationship(
        viewonly=True, back_populates="linked_actuator_group_increase",
        foreign_keys=[
            ClimateParameter.ecosystem_uid,
            ClimateParameter.linked_actuator_group_increase_name
        ],
    )
    climate_parameter_decrease: Mapped[list[ClimateParameter]] = relationship(
        viewonly=True, back_populates="linked_actuator_group_decrease",
        foreign_keys=[
            ClimateParameter.ecosystem_uid,
            ClimateParameter.linked_actuator_group_decrease_name
        ],
    )
    weather_parameter: Mapped[list[WeatherEvent]] = relationship(
        viewonly=True, back_populates="linked_actuator_group",
        foreign_keys=[
            WeatherEvent.ecosystem_uid,
            WeatherEvent.linked_actuator_group_name
        ],
    )

    def __repr__(self) -> str:
        return f"<HardwareGroup({self.name})>"


class Measure(Base, CachedCRUDMixin):
    __tablename__ = "measures"
    _lookup_keys = ["name"]
    _cache = caches.cache_measures

    id: Mapped[int] = mapped_column(primary_key=True)  # Use this as PK as the name might be changed
    name: Mapped[str] = mapped_column(sa.String(length=32), unique=True)
    unit: Mapped[Optional[str]] = mapped_column(sa.String(length=32))

    # relationships
    hardware: Mapped[list[Hardware]] = relationship(
        back_populates="measures", secondary=AssociationHardwareMeasure.__table__)
    climate_parameters: Mapped[list[ClimateParameter]] = relationship(
        back_populates="linked_measure")

    def __repr__(self) -> str:
        return f"<Measure({self.name}, unit={self.unit})>"


class Plant(Base, CachedCRUDMixin, InConfigMixin):
    __tablename__ = "plants"
    _cache = caches.cache_plants

    uid: Mapped[str] = mapped_column(sa.String(length=16), primary_key=True)
    ecosystem_uid: Mapped[str] = mapped_column(sa.ForeignKey("ecosystems.uid"))
    name: Mapped[str] = mapped_column(sa.String(length=32))
    species: Mapped[Optional[str]] = mapped_column(sa.String(length=32), index=True)
    sowing_date: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(
        "Ecosystem", back_populates="plants", lazy="selectin")
    hardware: Mapped[list[Hardware]] = relationship(
        "Hardware", back_populates="plants", secondary=AssociationHardwarePlant.__table__,
        lazy="selectin")

    def __repr__(self) -> str:
        return (
            f"<Plant({self.uid}, name={self.name}, species={self.species}, "
            f"ecosystem_uid={self.ecosystem_uid})>"
        )

    async def attach_hardware(
            self,
            session: AsyncSession,
            hardware_uids: list[str],
    ) -> None:
        # Accumulator for hardware to attach
        hardware_to_attach: list[str] = []
        for hardware_uid in hardware_uids:
            hardware: Hardware | None = await Hardware.get(session, uid=hardware_uid)
            if hardware is None:
                raise RuntimeError("Hardware should be registered before plants")
            hardware_to_attach.append(hardware.uid)
            # Clear the cache of the hardware attached
            hardware_hash_key = create_hashable_key(uid=hardware.uid)
            Hardware._cache.pop(hardware_hash_key, None)
        # Link the new hardware
        if hardware_to_attach:
            await AssociationHardwarePlant.create_multiple(
                session,
                values=[{
                    "hardware_uid": hardware_uid,
                    "plant_uid": self.uid,
                } for hardware_uid in hardware_to_attach],
                _on_conflict_do="nothing",
            )

        # Unlink the hardware not linked anymore
        stmt = (
            delete(AssociationHardwarePlant)
            .where(AssociationHardwarePlant.plant_uid == self.uid)
            # Must be kept separate or it won't compile properly
            .where(AssociationHardwarePlant.hardware_uid.not_in(hardware_to_attach))
        )
        result = await session.execute(stmt)
        # Clear the cache of the hardware removed. Which ones were removed is
        # unknown without a prior SELECT, so clear the whole cache
        if result.rowcount:  # ty: ignore[missing-attribute]
            Hardware._cache.clear()

    @classmethod
    async def create(  # ty: ignore[incompatible-method-override]  # see `UpsertCRUDMixin.create()`
            cls,
            session: AsyncSession,
            /,
            values: dict | None = None,
            _on_conflict_do: on_conflict_opt = None,
            *,
            uid: str,
    ) -> None:
        values = values or {}
        hardware = values.pop("hardware", None)
        await super().create(session, values=values, _on_conflict_do=_on_conflict_do, uid=uid)
        if hardware is not None:
            plant = await cls.get(session, uid=uid)
            assert plant is not None
            await plant.attach_hardware(session, hardware)
            # Clear cache as hardware have been added
            hash_key = create_hashable_key(uid=uid)
            cls._cache.pop(hash_key, None)

    @classmethod
    async def update(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: dict,
            *,
            uid: str,
    ) -> None:
        hardware = values.pop("hardware", None)
        await super().update(session, uid=uid, values=values)
        if hardware is not None:
            plant = await cls.get(session, uid=uid)
            assert plant is not None
            await plant.attach_hardware(session, hardware)
            # Clear cache as hardware have been added
            hash_key = create_hashable_key(uid=uid)
            cls._cache.pop(hash_key, None)

    @classmethod
    async def get_by_id(
            cls,
            session: AsyncSession,
            /,
            plant_id: str,
    ) -> Self | None:
        stmt = (
            select(cls)
            .where(
                (cls.uid == plant_id)
                | (cls.name == plant_id)
            )
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    @classmethod
    async def get_multiple_by_id(
            cls,
            session: AsyncSession,
            /,
            plants_id: list[str] | str | None = None,
            in_config: bool | None = None,
    ) -> Sequence[Self]:
        stmt = select(cls)
        if plants_id:
            if isinstance(plants_id, str):
                plants_id = [plants_id]
            stmt = stmt.where(
                (cls.uid.in_(plants_id))
                | (cls.name.in_(plants_id))
            )
        if in_config is not None:
            stmt = stmt.where(cls.in_config == in_config)
        result = await session.execute(stmt)
        return result.scalars().all()


# ---------------------------------------------------------------------------
#   Sensors data
# ---------------------------------------------------------------------------
class BaseSensorData(Base):
    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True)
    ecosystem_uid: Mapped[str] = mapped_column(sa.String(length=8), sa.ForeignKey("ecosystems.uid"))
    sensor_uid: Mapped[str] = mapped_column(sa.String(length=16), sa.ForeignKey("hardware.uid"))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime)
    measure: Mapped[str] = mapped_column(sa.String(length=32), sa.ForeignKey("measures.name"))
    value: Mapped[float] = mapped_column(sa.Float(precision=2))


class SensorDataCache(BaseSensorData, CacheMixin):
    __tablename__ = "sensor_temp"
    __bind_key__ = "transient"
    _lookup_keys = ["ecosystem_uid", "sensor_uid", "measure"]
    __table_args__ = (
        UniqueConstraint(
            "ecosystem_uid", "sensor_uid", "measure",
            name="uq_sensor_temp_ecosystem_uid"
        ),
    )

    logged: Mapped[bool] = mapped_column(default=False, onupdate=_Return(False))

    @classmethod
    def get_ttl(cls) -> int:
        return current_app.config["ECOSYSTEM_TIMEOUT"]

    @classmethod
    async def get_recent_timed_values(
            cls,
            session: AsyncSession,
            sensor_uid: str,
            measure: str,
    ) -> Sequence[Row[datetime, float]]:
        await cls.remove_expired(session)
        sub_stmt = (
            select(cls.id, sa_max(cls.timestamp))
            .group_by(cls.sensor_uid, cls.measure)
            .subquery()
        )
        stmt = (
            select(cls.timestamp, cls.value)
            .join(sub_stmt, cls.id == sub_stmt.c.id)
            .where(cls.sensor_uid == sensor_uid)
            .where(cls.measure == measure)
            .order_by(cls.timestamp.asc())
        )
        result = await session.execute(stmt)
        return result.all()


class BaseSensorDataRecord(BaseSensorData, UpsertCRUDMixin):
    __abstract__ = True


class SensorDataRecord(BaseSensorDataRecord, CRUDMixin, ArchivableMixin):
    __tablename__ = "sensor_records"
    _archive_table = "sensor_records_archive"
    _archive_column = "timestamp"
    _lookup_keys = ["sensor_uid", "timestamp", "measure"]
    # The column order matters: the constraint's index also backs the queries
    #  filtering on "sensor_uid" and a time window, with or without "measure"
    __table_args__ = (
        sa.UniqueConstraint(
            "sensor_uid", "timestamp", "measure",
            name="uq_sensor_records_sensor_uid",
        ),
    )

    # Indexed for the archiver
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime, index=True)

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(back_populates="sensor_records")
    sensor: Mapped[Hardware] = relationship(back_populates="sensor_records")

    @classmethod
    def get_time_limit(cls) -> int | None:
        return current_app.config["SENSOR_ARCHIVING_PERIOD"]

    @classmethod
    @cached(caches.cache_sensors_value, key_hasher=hash_get)
    async def get_timed_values(
            cls,
            session: AsyncSession,
            *,
            sensor_uid: str,
            measure_name: str,
            time_window: TimeWindow
    ) -> Sequence[Row[datetime, float]]:
        stmt = (
            select(cls.timestamp, cls.value)
            .where(cls.measure == measure_name)
            .where(cls.sensor_uid == sensor_uid)
            .where(
                (cls.timestamp > time_window.start)
                & (cls.timestamp <= time_window.end)
            )
            .order_by(cls.timestamp.asc())
        )
        result = await session.execute(stmt)
        return result.all()


# ---------------------------------------------------------------------------
#   Sensor alarms
# ---------------------------------------------------------------------------
class SensorAlarm(Base):
    __tablename__ = "sensor_alarms"

    id: Mapped[int] = mapped_column(primary_key=True)
    sensor_uid: Mapped[str] = mapped_column(sa.String(length=16), sa.ForeignKey("hardware.uid"))
    ecosystem_uid: Mapped[str] = mapped_column(sa.ForeignKey("ecosystems.uid"))
    measure: Mapped[str] = mapped_column(sa.String(length=32), sa.ForeignKey("measures.name"))
    position: Mapped[gv.Position] = mapped_column()
    delta: Mapped[float] = mapped_column()
    level: Mapped[gv.WarningLevel] = mapped_column(SQLIntEnum(gv.WarningLevel), default=gv.WarningLevel.low)
    timestamp_from: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    timestamp_to: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp(), onupdate=func.current_timestamp())
    timestamp_max: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    seen_on: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)
    seen_by: Mapped[Optional[int]] = mapped_column()

    @classmethod
    async def create(
            cls,
            session: AsyncSession,
            values: dict,
    ) -> None:
        values = {**values}  # Don't mutate original values
        timestamp = values.pop("timestamp")
        stmt = (
            insert(cls)
            .values(
                **values,
                timestamp_from=timestamp,
                timestamp_to=timestamp,
                timestamp_max=timestamp,
            )
        )
        await session.execute(stmt)

    @classmethod
    async def get(
            cls,
            session: AsyncSession,
            sensor_uid: str,
            measure: str,
            time_limit: timedelta,
    ) -> Self | None:
        datetime_limit = datetime.now(timezone.utc) - time_limit
        stmt = (
            select(cls)
            .where(
                (cls.sensor_uid == sensor_uid)
                & (cls.measure == measure)
                & (cls.timestamp_to > datetime_limit)
            )
            .order_by(cls.timestamp_to.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        return result.scalars().first()

    @classmethod
    async def get_multiple(
            cls,
            session: AsyncSession,
            ecosystem_uid: str | list[str] | None = None,
            sensor_uid: str | list[str] | None = None,
            measure: str | list[str] | None = None,
            time_limit: timedelta = timedelta(days=7),
    ) -> Sequence[Self]:
        datetime_limit = datetime.now(timezone.utc) - time_limit
        stmt = (
            select(cls)
            .where(cls.timestamp_to > datetime_limit)
            .order_by(cls.timestamp_to.asc())
        )
        if ecosystem_uid is not None:
            if isinstance(ecosystem_uid, str):
                ecosystem_uid = [ecosystem_uid, ]
            stmt = stmt.where(cls.ecosystem_uid.in_(ecosystem_uid))
        if sensor_uid is not None:
            if isinstance(sensor_uid, str):
                sensor_uid = [sensor_uid, ]
            stmt = stmt.where(cls.sensor_uid.in_(sensor_uid))
        if measure is not None:
            if isinstance(measure, str):
                measure = [measure, ]
            stmt = stmt.where(cls.measure.in_(measure))
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def get_recent(
            cls,
            session: AsyncSession,
            sensor_uid: str,
            measure: str,
            time_limit: timedelta = timedelta(minutes=35),
    ) -> Self | None:
        return await cls.get(
            session, sensor_uid=sensor_uid, measure=measure, time_limit=time_limit)

    @classmethod
    async def create_or_lengthen(
            cls,
            session: AsyncSession,
            values: dict,
    ) -> None:
        stmt = (
            select(cls.id, cls.delta, cls.timestamp_to)
            .where(
                (cls.sensor_uid == values["sensor_uid"])
                & (cls.measure == values["measure"])
                & (cls.timestamp_to > datetime.now(tz=timezone.utc) - timedelta(minutes=35))
            )
            .order_by(cls.timestamp_to.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        row = result.first()
        # Create the alarm if it doesn't exist
        if row is None:
            await cls.create(session, values=values)
            return
        # Only extend the alarm if the timestamp is newer than the logged one.
        # Might happen when receiving alarms out of order
        if values["timestamp"] < row.timestamp_to:
            return
        updated_values = {"timestamp_to": values["timestamp"]}
        # Update delta and level if it changes
        if values["delta"] > row.delta:
            updated_values["delta"] = values["delta"]
            updated_values["level"] = values["level"]
            updated_values["timestamp_max"] = values["timestamp"]
        stmt = (
            update(cls)
            .where(cls.id == row.id)
            .values(updated_values)
        )
        await session.execute(stmt)

    @classmethod
    async def mark_as_seen(
            cls,
            session: AsyncSession,
            alarm_id: int,
            user_id: int,
    ) -> None:
        stmt = (
            update(cls)
            .where(
                (cls.id == alarm_id)
                & (cls.seen_on == None)  # Make sure we don't mark twice
            )
            .values({
                "seen_on": datetime.now(timezone.utc),
                "seen_by": user_id,
            })
        )
        await session.execute(stmt)


# ---------------------------------------------------------------------------
#   Actuators data
# ---------------------------------------------------------------------------
class BaseActuatorRecord(Base, UpsertCRUDMixin):
    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True)
    ecosystem_uid: Mapped[str] = mapped_column(sa.String(length=8), sa.ForeignKey("ecosystems.uid"))
    group: Mapped[str] = mapped_column(sa.String(length=32))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime)
    active: Mapped[bool] = mapped_column(default=False)
    mode: Mapped[gv.ActuatorMode] = mapped_column(default=gv.ActuatorMode.automatic)
    status: Mapped[bool] = mapped_column(default=False)
    level: Mapped[Optional[float]] = mapped_column(sa.Float(precision=2), default=None)

    @classmethod
    async def get_timed_values(
            cls,
            session: AsyncSession,
            ecosystem_uid: str,
            actuator_group: str,
            time_window: TimeWindow,
    ) -> Sequence[Row[datetime, bool, gv.ActuatorMode, bool, float | None]]:
        stmt = (
            select(cls.timestamp, cls.active, cls.mode, cls.status, cls.level)
            .where(cls.ecosystem_uid == ecosystem_uid)
            .where(cls.group == actuator_group)
            .where(
                (cls.timestamp > time_window.start)
                & (cls.timestamp <= time_window.end)
            )
            .order_by(cls.timestamp.asc())
        )
        result = await session.execute(stmt)
        return result.all()


class ActuatorRecord(BaseActuatorRecord, CRUDMixin, ArchivableMixin):
    __tablename__ = "actuator_records"
    _archive_table = "actuator_records_archive"
    _archive_column = "timestamp"
    __table_args__ = (
        sa.UniqueConstraint(
            "ecosystem_uid", "group", "timestamp",
            name="uq_actuator_records_ecosystem_uid",
        ),
        # Dual foreign key constraint
        sa.ForeignKeyConstraint(
            ["ecosystem_uid", "group"],
            ["hardware_groups.ecosystem_uid", "hardware_groups.name"],
            name="fk_actuator_records_hardware_groups",
        ),
    )

    # Indexed for the archiver
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime, index=True)

    # relationships
    ecosystem: Mapped[Ecosystem] = relationship(back_populates="actuator_records")

    @classmethod
    def get_time_limit(cls) -> int | None:
        return current_app.config["ACTUATOR_ARCHIVING_PERIOD"]


# ---------------------------------------------------------------------------
#   Gaia warnings
# ---------------------------------------------------------------------------
class BaseGaiaWarning(Base, CRUDMixin):
    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True)
    level: Mapped[gv.WarningLevel] = mapped_column(SQLIntEnum(gv.WarningLevel), default=gv.WarningLevel.low)
    title: Mapped[str] = mapped_column(sa.String(length=256))
    description: Mapped[str] = mapped_column(sa.String(length=2048))
    created_on: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    created_by: Mapped[str] = mapped_column(sa.String(length=8), sa.ForeignKey("ecosystems.uid"), index=True)
    seen_on: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)
    seen_by: Mapped[Optional[int]] = mapped_column()
    solved_on: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)
    solved_by: Mapped[Optional[int]] = mapped_column()

    @property
    def seen(self) -> bool:
        return self.seen_on is not None

    @property
    def solved(self) -> bool:
        return self.solved_on is not None

    @classmethod
    async def mark_as_seen(
            cls,
            session: AsyncSession,
            /,
            warning_id: int,
            user_id: int,
    ) -> None:
        stmt = (
            update(cls)
            .where(
                (cls.id == warning_id)
                & (cls.seen_on == None)  # Make sure we don't mark twice
            )
            .values({
                "seen_on": datetime.now(timezone.utc),
                "seen_by": user_id,
            })
        )
        await session.execute(stmt)
        caches.cache_warnings.clear()

    @classmethod
    async def mark_as_solved(
            cls,
            session: AsyncSession,
            /,
            warning_id: int,
            user_id: int,
    ) -> None:
        stmt = (
            update(cls)
            .where(
                (cls.id == warning_id)
                & (cls.solved_on == None)  # Make sure we don't mark twice
            )
            .values({
                "solved_on": datetime.now(timezone.utc),
                "solved_by": user_id,
            })
        )
        await session.execute(stmt)
        await cls.mark_as_seen(session, warning_id=warning_id, user_id=user_id)
        caches.cache_warnings.clear()


class GaiaWarning(BaseGaiaWarning, ArchivableMixin):
    __tablename__ = "warnings"
    _archive_table = "warnings_archive"
    _archive_column = "solved_on"

    @classmethod
    def get_time_limit(cls) -> int | None:
        return current_app.config["WARNING_ARCHIVING_PERIOD"]

    @classmethod
    @cached(caches.cache_warnings, key_hasher=hash_get)
    async def get_multiple(
            cls,
            session: AsyncSession,
            /,
            show_solved: bool = False,
            ecosystems: str | list[str] | None = None,
            limit: int = 10,
    ) -> Sequence[Self]:
        stmt = (
            select(cls)
            .order_by(cls.created_on.desc())
            .limit(limit)
        )
        if ecosystems:
            if isinstance(ecosystems, str):
                ecosystems = ecosystems.split(",")
            stmt = stmt.where(cls.created_by.in_(ecosystems))
        if not show_solved:
            stmt = stmt.where(cls.solved_on == None)
        result = await session.execute(stmt)
        return result.scalars().all()


# ---------------------------------------------------------------------------
#   CRUD requests
# ---------------------------------------------------------------------------
class CrudRequest(Base, UpsertCRUDMixin):
    __tablename__ = "crud_requests"

    uuid: Mapped[UUID] = mapped_column(primary_key=True)
    engine_uid: Mapped[str] = mapped_column(sa.ForeignKey("engines.uid"))
    # Can be null when creating an ecosystem, as it hasn't been generated yet
    ecosystem_uid: Mapped[Optional[str]] = mapped_column(sa.ForeignKey("ecosystems.uid"))
    # Whether the request is still to be sent to Gaia. A request without `result`
    #  isn't always pending: Gaia can have received it and not answered (yet)
    pending: Mapped[bool] = mapped_column(default=False)
    created_on: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    result: Mapped[Optional[gv.Result]] = mapped_column()
    action: Mapped[gv.CrudAction] = mapped_column()
    target: Mapped[str] = mapped_column(sa.String(length=32))
    payload: Mapped[Optional[str]] = mapped_column(sa.String(length=1024))
    message: Mapped[Optional[str]] = mapped_column(sa.String(length=256))

    @property
    def completed(self) -> bool:
        return self.result is not None

    @classmethod
    async def log(
            cls,
            session: AsyncSession,
            /,
            payload: gv.CrudPayloadDict,
            pending: bool = False,
    ) -> None:
        """Log the request described by a "crud" event payload."""
        uuid = payload["uuid"]
        await cls.create(
            session,
            uuid=UUID(uuid) if isinstance(uuid, str) else uuid,
            values={
                "engine_uid": payload["routing"]["engine_uid"],
                "ecosystem_uid": payload["routing"]["ecosystem_uid"],
                "pending": pending,
                # The database's default has a precision of a second, which is
                #  not enough to send the pending requests in order
                "created_on": datetime.now(timezone.utc),
                "action": payload["action"],
                "target": payload["target"],
                "payload": json.dumps(payload["kwargs"]).decode("utf-8"),
            }
        )

    def to_payload(self) -> gv.CrudPayloadDict:
        """The payload of the "crud" event the request was logged from."""
        return gv.CrudPayload(
            uuid=self.uuid,
            routing=gv.Route(
                engine_uid=self.engine_uid,
                ecosystem_uid=self.ecosystem_uid,
            ),
            action=self.action,
            target=self.target,
            kwargs=json.loads(self.payload) if self.payload else {},
        ).model_dump()

    @classmethod
    async def get_pending(
            cls,
            session: AsyncSession,
            /,
            engine_uid: str,
    ) -> Sequence[Self]:
        stmt = (
            select(cls)
            .where(cls.engine_uid == engine_uid)
            .where(cls.pending == True)
            .order_by(cls.created_on.asc())
        )
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def get_for_engine(
            cls,
            session: AsyncSession,
            /,
            engine_uid: str,
            limit: int = 10,
    ) -> Sequence[Self]:
        stmt = (
            select(cls)
            .where(cls.engine_uid == engine_uid)
            .limit(limit)
        )
        result = await session.execute(stmt)
        return result.scalars().all()


# ---------------------------------------------------------------------------
#   Ecosystem camera pictures
# ---------------------------------------------------------------------------
class CameraPicture(Base, UpsertCRUDMixin):
    __tablename__ = "camera_pictures_info"
    __table_args__ = (
        UniqueConstraint(
            "ecosystem_uid", "camera_uid",
            name="uq_camera_pictures_info",
        ),
    )

    ecosystem_uid: Mapped[str] = mapped_column(
        sa.String(length=8), sa.ForeignKey("ecosystems.uid"), primary_key=True)
    camera_uid: Mapped[str] = mapped_column(
        sa.String(length=16), sa.ForeignKey("hardware.uid"), primary_key=True)
    path: Mapped[str] = mapped_column(sa.String(length=512))
    dimension: Mapped[tuple] = mapped_column(sa.JSON)
    depth: Mapped[str] = mapped_column(sa.String(length=16))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime)
    other_metadata: Mapped[Optional[dict]] = mapped_column(sa.JSON)

    # relationships
    camera: Mapped[Hardware] = relationship(lazy="selectin")

    def __repr__(self) -> str:
        return (
            f"<CameraPicture({self.ecosystem_uid}-{self.camera_uid}, "
            f"path={self.path}, timestamp={self.timestamp})>"
        )

    @property
    def camera_name(self) -> str:
        return self.camera.name
