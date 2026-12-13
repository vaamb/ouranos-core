from __future__ import annotations

from typing import Annotated

from fastapi import (
    APIRouter, Body, Depends, HTTPException, Path, Query, status)
from sqlalchemy.ext.asyncio import AsyncSession

import gaia_validators as gv

from ouranos.core.database.models.gaia import Ecosystem, EnvironmentParameter
from ouranos.web_server.auth import is_operator
from ouranos.web_server.dependencies import get_session
from ouranos.web_server.routes.gaia.utils import (
    ecosystem_or_abort, eids_desc, emit_crud_event, euid_desc, in_config_desc)
from ouranos.web_server.validate.gaia.ecosystem import (
    EnvironmentParameterCreationPayload, EnvironmentParameterUpdatePayload,
    EnvironmentParameterInfo, EcosystemEnvironmentParametersInfo)


router = APIRouter(
    prefix="/ecosystem",
    responses={404: {"description": "Not found"}},
    tags=["gaia/ecosystem/environment_parameter"],
)


env_parameter_desc = (
    "The environment parameter targeted. Leave empty to select them all")


async def environment_parameter_or_abort(
        session: AsyncSession,
        ecosystem_uid: str,
        parameter: str,
) -> EnvironmentParameter:
    environment_parameter = await EnvironmentParameter.get(
        session, ecosystem_uid=ecosystem_uid, parameter=parameter)
    if not environment_parameter:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No environment parameter found"
        )
    return environment_parameter


# ------------------------------------------------------------------------------
#   Ecosystem environment parameters
# ------------------------------------------------------------------------------
@router.get("/environment_parameter",
            response_model=list[EcosystemEnvironmentParametersInfo])
async def get_ecosystems_environment_parameters(
        *,
        ecosystems_id: Annotated[list[str] | None, Query(description=eids_desc)] = None,
        parameters: Annotated[
            list[gv.ClimateParameter] | None,
            Query(description=env_parameter_desc),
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
            "environment_parameters": await EnvironmentParameter.get_multiple(
            session, ecosystem_uid=ecosystem.uid, parameter=parameters)
        } for ecosystem in ecosystems
    ]
    return response


@router.get("/u/{ecosystem_uid}/environment_parameter",
            response_model=EcosystemEnvironmentParametersInfo)
async def get_ecosystem_environment_parameters(
        *,
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameters: Annotated[
            list[gv.ClimateParameter] | None,
            Query(description=env_parameter_desc),
        ] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    response = {
        "uid": ecosystem.uid,
        "name": ecosystem.name,
        "environment_parameters": await EnvironmentParameter.get_multiple(
            session, ecosystem_uid=ecosystem.uid, parameter=parameters)
    }
    return response


@router.post("/u/{ecosystem_uid}/environment_parameter/u",
             status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(is_operator)])
async def create_ecosystem_environment_parameter(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        payload: Annotated[
            EnvironmentParameterCreationPayload,
            Body(description="Creation information about the environment parameters"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    # Need `mode="json"` to serialize "gv.DEFAULT" to a str
    environment_parameter_dict = payload.model_dump(mode="json")
    parameter = environment_parameter_dict["parameter"]
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.create, "environment_parameter",
            environment_parameter_dict)
        return (
            f"Request to create the environment parameter '{parameter}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send environment parameter creation order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error "
                f"msg: `{e.__class__.__name__}: {e}`"
            ),
        )


@router.get("/u/{ecosystem_uid}/environment_parameter/u/{parameter}",
            response_model=EnvironmentParameterInfo)
async def get_ecosystem_environment_parameter(
        *,
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.ClimateParameter,
            Path(description="A climate parameter"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    env_parameter = await environment_parameter_or_abort(
        session, ecosystem.uid, parameter)
    return env_parameter


@router.put("/u/{ecosystem_uid}/environment_parameter/u/{parameter}",
            status_code=status.HTTP_202_ACCEPTED,
            dependencies=[Depends(is_operator)])
async def update_ecosystem_environment_parameter(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.ClimateParameter,
            Path(description="A climate parameter"),
        ],
        payload: Annotated[
            EnvironmentParameterUpdatePayload,
            Body(description="Updated information about the environment parameters"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    await environment_parameter_or_abort(session, ecosystem.uid, parameter)
    # Need `mode="json"` to serialize "gv.DEFAULT" to a str
    environment_parameter_dict = payload.model_dump(exclude_defaults=True, mode="json")
    environment_parameter_dict["parameter"] = parameter
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.update, "environment_parameter",
            environment_parameter_dict)
        return (
            f"Request to update the environment parameter '{parameter}' "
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


@router.delete("/u/{ecosystem_uid}/environment_parameter/u/{parameter}",
               status_code=status.HTTP_202_ACCEPTED,
               dependencies=[Depends(is_operator)])
async def delete_ecosystem_environment_parameter(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        parameter: Annotated[
            gv.ClimateParameter,
            Path(description="A climate parameter"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    await environment_parameter_or_abort(session, ecosystem.uid, parameter)
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.delete, "environment_parameter",
            {"parameter": parameter})
        return (
            f"Request to delete the environment parameter '{parameter}' "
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
