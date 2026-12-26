from __future__ import annotations

from typing import Annotated

from fastapi import (
    APIRouter, Body, Depends, HTTPException, Path, Query, status)
from sqlalchemy.ext.asyncio import AsyncSession

import gaia_validators as gv

from ouranos.core.database.models.gaia import ClimateParameter, Ecosystem
from ouranos.web_server.auth import is_operator
from ouranos.web_server.dependencies import get_session
from ouranos.web_server.routes.gaia.utils import (
    ecosystem_or_abort, eids_desc, emit_crud_event, euid_desc, in_config_desc)
from ouranos.web_server.validate.gaia.ecosystem import (
    ClimateParameterCreationPayload, ClimateParameterUpdatePayload,
    ClimateParameterInfo, EcosystemClimateParametersInfo)


router = APIRouter(
    prefix="/ecosystem",
    responses={404: {"description": "Not found"}},
    tags=["gaia/ecosystem/climate_parameter"],
)


climate_parameter_desc = (
    "The climate parameter targeted. Leave empty to select them all")


async def climate_parameter_or_abort(
        session: AsyncSession,
        ecosystem_uid: str,
        parameter: str,
) -> ClimateParameter:
    climate_parameter = await ClimateParameter.get(
        session, ecosystem_uid=ecosystem_uid, parameter=parameter)
    if not climate_parameter:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No climate parameter found"
        )
    return climate_parameter


# ------------------------------------------------------------------------------
#   Ecosystem climate parameters
# ------------------------------------------------------------------------------
@router.get("/climate_parameter",
            response_model=list[EcosystemClimateParametersInfo])
async def get_ecosystems_climate_parameters(
        *,
        ecosystems_id: Annotated[list[str] | None, Query(description=eids_desc)] = None,
        parameters: Annotated[
            list[gv.ClimateParameter] | None,
            Query(description=climate_parameter_desc),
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
            "climate_parameters": await ClimateParameter.get_multiple(
            session, ecosystem_uid=ecosystem.uid, parameter=parameters)
        } for ecosystem in ecosystems
    ]
    return response


@router.get("/u/{ecosystem_uid}/climate_parameter",
            response_model=EcosystemClimateParametersInfo)
async def get_ecosystem_climate_parameters(
        *,
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameters: Annotated[
            list[gv.ClimateParameter] | None,
            Query(description=climate_parameter_desc),
        ] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    response = {
        "uid": ecosystem.uid,
        "name": ecosystem.name,
        "climate_parameters": await ClimateParameter.get_multiple(
            session, ecosystem_uid=ecosystem.uid, parameter=parameters)
    }
    return response


@router.post("/u/{ecosystem_uid}/climate_parameter/u",
             status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(is_operator)])
async def create_ecosystem_climate_parameter(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        payload: Annotated[
            ClimateParameterCreationPayload,
            Body(description="Creation information about the climate parameters"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    # Need `mode="json"` to serialize "gv.DEFAULT" to a str
    climate_parameter_dict = payload.model_dump(mode="json")
    parameter = climate_parameter_dict["parameter"]
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.create, "climate_parameter",
            climate_parameter_dict)
        return (
            f"Request to create the climate parameter '{parameter}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send climate parameter creation order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error "
                f"msg: `{e.__class__.__name__}: {e}`"
            ),
        )


@router.get("/u/{ecosystem_uid}/climate_parameter/u/{parameter}",
            response_model=ClimateParameterInfo)
async def get_ecosystem_climate_parameter(
        *,
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.ClimateParameter,
            Path(description="A climate parameter"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    climate_parameter = await climate_parameter_or_abort(
        session, ecosystem.uid, parameter)
    return climate_parameter


@router.put("/u/{ecosystem_uid}/climate_parameter/u/{parameter}",
            status_code=status.HTTP_202_ACCEPTED,
            dependencies=[Depends(is_operator)])
async def update_ecosystem_climate_parameter(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.ClimateParameter,
            Path(description="A climate parameter"),
        ],
        payload: Annotated[
            ClimateParameterUpdatePayload,
            Body(description="Updated information about the climate parameters"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    await climate_parameter_or_abort(session, ecosystem.uid, parameter)
    # Need `mode="json"` to serialize "gv.DEFAULT" to a str
    climate_parameter_dict = payload.model_dump(exclude_defaults=True, mode="json")
    climate_parameter_dict["parameter"] = parameter
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.update, "climate_parameter",
            climate_parameter_dict)
        return (
            f"Request to update the climate parameter '{parameter}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send climate parameter update order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error msg: `{e.__class__.__name__}: {e}`"
            ),
        )


@router.delete("/u/{ecosystem_uid}/climate_parameter/u/{parameter}",
               status_code=status.HTTP_202_ACCEPTED,
               dependencies=[Depends(is_operator)])
async def delete_ecosystem_climate_parameter(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.ClimateParameter,
            Path(description="A climate parameter"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    await climate_parameter_or_abort(session, ecosystem.uid, parameter)
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.delete, "climate_parameter",
            {"parameter": parameter})
        return (
            f"Request to delete the climate parameter '{parameter}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send climate parameter update order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error msg: `{e.__class__.__name__}: {e}`"
            ),
        )
