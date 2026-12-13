from __future__ import annotations

from typing import Annotated

from fastapi import (
    APIRouter, Body, Depends, HTTPException, Path, Query, status)
from sqlalchemy.ext.asyncio import AsyncSession

import gaia_validators as gv

from ouranos.core.database.models.gaia import Ecosystem, WeatherEvent
from ouranos.web_server.auth import is_operator
from ouranos.web_server.dependencies import get_session
from ouranos.web_server.routes.gaia.utils import (
    ecosystem_or_abort, eids_desc, emit_crud_event, euid_desc, in_config_desc)
from ouranos.web_server.validate.gaia.ecosystem import (
    WeatherEventCreationPayload, WeatherEventUpdatePayload, WeatherEventInfo,
    EcosystemWeatherEventsInfo)


router = APIRouter(
    prefix="/ecosystem",
    responses={404: {"description": "Not found"}},
    tags=["gaia/ecosystem/weather_event"],
)


weather_param_desc = (
    "The weather parameter targeted. Leave empty to select them all")


async def weather_event_or_abort(
        session: AsyncSession,
        ecosystem_uid: str,
        parameter: str,
) -> WeatherEvent:
    weather_event = await WeatherEvent.get(
        session, ecosystem_uid=ecosystem_uid, parameter=parameter)
    if not weather_event:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No weather event found"
        )
    return weather_event


# ------------------------------------------------------------------------------
#   Weather events
# ------------------------------------------------------------------------------
@router.get("/weather_event",
            response_model=list[EcosystemWeatherEventsInfo])
async def get_ecosystems_weather_events(
        *,
        ecosystems_id: Annotated[list[str] | None, Query(description=eids_desc)] = None,
        parameters: Annotated[
            list[gv.WeatherParameter] | None | None,
            Query(description=weather_param_desc)
        ] = None,
        in_config: Annotated[bool | None, Query(description=in_config_desc)] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystems = await Ecosystem.get_multiple_by_id(
        session, ecosystems_id=ecosystems_id, in_config=in_config)
    response = [
        {
            "uid": ecosystem.uid,
            "name": ecosystem.name,
            "weather_events": await WeatherEvent.get_multiple(
            session, ecosystem_uid=ecosystem.uid, parameter=parameters)
        } for ecosystem in ecosystems
    ]
    return response


@router.get("/u/{ecosystem_uid}/weather_event",
            response_model=EcosystemWeatherEventsInfo)
async def get_ecosystem_weather_events(
        *,
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameters: Annotated[
            list[gv.WeatherParameter] | None | None,
            Query(description=weather_param_desc)
        ] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    response = {
        "uid": ecosystem.uid,
        "name": ecosystem.name,
        "weather_events": await WeatherEvent.get_multiple(
            session, ecosystem_uid=ecosystem.uid, parameter=parameters)
    }
    return response


@router.post("/u/{ecosystem_uid}/weather_event/u",
             status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(is_operator)])
async def create_ecosystem_weather_event(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        payload: Annotated[
            WeatherEventCreationPayload,
            Body(description="Creation information about the weather event"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    # Need `mode="json"` to serialize "gv.DEFAULT" to a str
    weather_event_dict = payload.model_dump(mode="json")
    parameter = weather_event_dict["parameter"]
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.create, "weather_event",
            weather_event_dict)
        return (
            f"Request to create the weather event '{parameter}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send weather event creation order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error "
                f"msg: `{e.__class__.__name__}: {e}`"
            ),
        )


@router.get("/u/{ecosystem_uid}/weather_event/u/{parameter}",
            response_model=WeatherEventInfo)
async def get_ecosystem_weather_event(
        *,
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.WeatherParameter,
            Path(description="A weather parameter"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    weather_event = await weather_event_or_abort(
        session, ecosystem.uid, parameter)
    return weather_event


@router.put("/u/{ecosystem_uid}/weather_event/u/{parameter}",
            status_code=status.HTTP_202_ACCEPTED,
            dependencies=[Depends(is_operator)])
async def update_ecosystem_weather_event(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.WeatherParameter,
            Path(description="A weather parameter"),
        ],
        payload: Annotated[
            WeatherEventUpdatePayload,
            Body(description="Updated information about the weather parameters"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    await weather_event_or_abort(session, ecosystem.uid, parameter)
    # Need `mode="json"` to serialize "gv.DEFAULT" to a str
    weather_event_dict = payload.model_dump(exclude_defaults=True, mode="json")
    weather_event_dict["parameter"] = parameter
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.update, "weather_event",
            weather_event_dict)
        return (
            f"Request to update the weather parameter '{parameter}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send environment parameter update order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error msg: `{e.__class__.__name__}: {e}`"
            ),
        )


@router.delete("/u/{ecosystem_uid}/weather_event/u/{parameter}",
               status_code=status.HTTP_202_ACCEPTED,
               dependencies=[Depends(is_operator)])
async def delete_ecosystem_weather_event(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.WeatherParameter,
            Path(description="A climate parameter"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    await weather_event_or_abort(session, ecosystem.uid, parameter)
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.delete, "weather_event",
            {"parameter": parameter})
        return (
            f"Request to delete the weather parameter '{parameter}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send weather parameter update order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error msg: `{e.__class__.__name__}: {e}`"
            ),
        )
