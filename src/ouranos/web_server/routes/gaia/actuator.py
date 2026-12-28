from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import (
    APIRouter, Body, Depends, HTTPException, Path, Query, status)
import humanize
from sqlalchemy.ext.asyncio import AsyncSession

from dispatcher import AsyncDispatcher
import gaia_validators as gv

from ouranos.core.database.models.gaia import ActuatorState, Ecosystem
from ouranos.core.database.models.utils import TimeWindow
from ouranos.core.dispatchers import DispatcherFactory
from ouranos.web_server.auth import is_operator
from ouranos.web_server.dependencies import get_session, get_time_window
from ouranos.web_server.routes.gaia.utils import (
    ecosystem_or_abort, eids_desc, euid_desc, in_config_desc)
from ouranos.web_server.validate.gaia.ecosystem import (
    EcosystemActuatorInfo, EcosystemActuatorRecords, EcosystemTurnActuatorPayload)


router = APIRouter(
    prefix="/ecosystem",
    responses={404: {"description": "Not found"}},
    tags=["gaia/ecosystem/actuator"],
)


# ------------------------------------------------------------------------------
#   Ecosystem actuators state
# ------------------------------------------------------------------------------
@router.get("/actuators_state", response_model=list[EcosystemActuatorInfo])
async def get_ecosystems_actuators_status(
        *,
        ecosystems_id: Annotated[list[str] | None, Query(description=eids_desc)] = None,
        in_config: Annotated[bool | None, Query(description=in_config_desc)] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystems = await Ecosystem.get_multiple_by_id(
        session, ecosystems_id=ecosystems_id, in_config=in_config)
    response = [
        {
            "uid": ecosystem.uid,
            "name": ecosystem.name,
            "actuators_state": await ecosystem.get_actuators_state(session)
        } for ecosystem in ecosystems
    ]
    return response


@router.get("/u/{ecosystem_uid}/actuators_state",
            response_model=EcosystemActuatorInfo)
async def get_ecosystem_actuators_status(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    response = {
        "uid": ecosystem.uid,
        "name": ecosystem.name,
        "actuators_state": await ecosystem.get_actuators_state(session)
    }
    return response


@router.get("/u/{ecosystem_uid}/actuator_records/u/{actuator_group}",
            response_model=EcosystemActuatorRecords)
async def get_ecosystem_actuator_records(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        actuator_group: Annotated[
            str,
            Path(description="The actuator group to search for"),
        ],
        time_window: Annotated[
            TimeWindow,
            Depends(get_time_window(rounding=10, grace_time=60)),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    response = {
        "uid": ecosystem.uid,
        "name": ecosystem.name,
        "group": actuator_group,
        "span": (time_window.start, time_window.end),
        "values": await ecosystem.get_timed_values(
            session, actuator_group, time_window),
        # order is added by the serializer
    }
    return response


@router.put("/u/{ecosystem_uid}/turn_actuator/u/{actuator_group}",
            status_code=status.HTTP_202_ACCEPTED,
            dependencies=[Depends(is_operator)])
async def turn_actuator(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        actuator_group: Annotated[
            str,
            Path(description="The actuator group targeted"),
        ],
        payload: Annotated[
            EcosystemTurnActuatorPayload,
            Body(description="Instruction for the actuator"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    # Every actuator group of the ecosystem has a state
    actuator_state = await ActuatorState.get(
        session, ecosystem_uid=ecosystem_uid, group=actuator_group)
    if actuator_state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No actuator group '{actuator_group}' found in ecosystem '{ecosystem_uid}'",
        )
    instruction_dict = payload.model_dump()
    mode: gv.ActuatorModePayload = instruction_dict["mode"]
    countdown = instruction_dict["countdown"]
    if countdown:
        try:
            humanized_countdown = humanize.time.precisedelta(
                timedelta(seconds=countdown), minimum_unit="seconds",
                format="%0.0f")
        except OverflowError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The countdown is too long"
            )
        extra = f" in {humanized_countdown}"
    else:
        extra = ""
    dispatcher: AsyncDispatcher = DispatcherFactory.get("application-internal")
    sent = await ecosystem.turn_actuator(
        dispatcher, actuator_group, mode, countdown)
    if not sent:
        # Don't save it: turning an actuator later could be unwanted
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The message broker cannot be reached, the actuator was not turned"
        )
    return (
        f"Request to turn {ecosystem.name}'s {actuator_group} "
        f"actuator to mode '{mode.name}'{extra} successfully sent."
    )
