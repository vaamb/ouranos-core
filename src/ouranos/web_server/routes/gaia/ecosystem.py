from __future__ import annotations

from typing import Annotated

from fastapi import (
    APIRouter, Body, Depends, HTTPException, Path, Query, status)
from sqlalchemy.ext.asyncio import AsyncSession

from dispatcher import AsyncDispatcher
import gaia_validators as gv

from ouranos.core.database.models.gaia import Ecosystem, NycthemeralCycle
from ouranos.core.dispatchers import DispatcherFactory
from ouranos.web_server.auth import is_operator
from ouranos.web_server.dependencies import get_session
from ouranos.web_server.routes.gaia.utils import (
    ecosystem_or_abort, eids_desc, emit_crud_event, euid_desc)
from ouranos.web_server.validate.gaia.ecosystem import (
    EcosystemCreationPayload, EcosystemBaseInfoUpdatePayload, EcosystemInfo,
    EcosystemManagementUpdatePayload, EcosystemManagementInfo, ManagementInfo,
    EcosystemLightInfo, NycthemeralCycleUpdatePayload)


router = APIRouter(
    prefix="/ecosystem",
    responses={404: {"description": "Not found"}},
    tags=["gaia/ecosystem"],
)


in_config_desc = (
        "Select the ecosystems in use (True) or the ones that have been removed "
        "(False). 'recent' only selects ecosystems in use")


# ------------------------------------------------------------------------------
#   Base ecosystem info
# ------------------------------------------------------------------------------
@router.get("", response_model=list[EcosystemInfo])
async def get_ecosystems(
        *,
        ecosystems_id: Annotated[list[str] | None, Query(description=eids_desc)] = None,
        in_config: Annotated[bool | None, Query(description=in_config_desc)] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystems = await Ecosystem.get_multiple_by_id(
        session, ecosystems_id=ecosystems_id, in_config=in_config)
    return ecosystems


@router.post("/u",
             status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(is_operator)])
async def create_ecosystem(
        payload: Annotated[
            EcosystemCreationPayload,
            Body(description="Information about the new ecosystem"),
        ],
):
    ecosystem_dict = payload.model_dump()
    try:
        # Special case of dispatcher.emit as the ecosystem doesn't exist yet
        dispatcher: AsyncDispatcher = DispatcherFactory.get("application-internal")
        await dispatcher.emit(
            event="crud",
            data=gv.CrudPayload(
                routing=gv.Route(
                    engine_uid=ecosystem_dict["engine_uid"],
                ),
                action=gv.CrudAction.create,
                target="ecosystem",
                kwargs=ecosystem_dict,
            ).model_dump(),  # ty: ignore[invalid-argument-type]  # TypedDict vs dict
            namespace="aggregator-internal",
        )
        return (
            f"Request to create the new ecosystem '{ecosystem_dict['name']}' "
            f"successfully sent to engine '{ecosystem_dict['engine_uid']}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send ecosystem creation order to engine for "
                f"ecosystem '{ecosystem_dict['name']}'. Error msg: "
                f"`{e.__class__.__name__}: {e}`"
            ),
        )


@router.get("/u/{ecosystem_id}", response_model=EcosystemInfo)
async def get_ecosystem(
        ecosystem_id: Annotated[
            str,
            Path(description="An ecosystem id, either its uid or its name"),
        ],
        session: Annotated [AsyncSession, Depends(get_session)],
):
    ecosystem = await Ecosystem.get_by_id(session, ecosystem_id=ecosystem_id)
    if ecosystem is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No ecosystem(s) found"
        )
    return ecosystem


@router.put("/u/{ecosystem_uid}",
            status_code=status.HTTP_202_ACCEPTED,
            dependencies=[Depends(is_operator)])
async def update_ecosystem(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        payload: Annotated[
            EcosystemBaseInfoUpdatePayload,
            Body(description="Updated information about the ecosystem"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    ecosystem_dict = payload.model_dump(exclude_defaults=True)
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.update, "ecosystem",
            {"ecosystem_id": ecosystem.uid, **ecosystem_dict})
        return (
            f"Request to update the ecosystem '{ecosystem.name}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send ecosystem creation order to engine for "
                f"ecosystem '{ecosystem_uid}'. Error msg: `{e.__class__.__name__}: {e}`"
            ),
        )


@router.delete("/u/{ecosystem_uid}",
               status_code=status.HTTP_202_ACCEPTED,
               dependencies=[Depends(is_operator)])
async def delete_ecosystem(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.delete, "ecosystem",
            {"ecosystem_id": ecosystem.uid})
        return (
            f"Request to delete the ecosystem '{ecosystem.name}' "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send delete order order ecosystem with uid "
                f"'{ecosystem_uid}'. Error msg: `{e.__class__.__name__}: {e}`"
            ),
        )


# ------------------------------------------------------------------------------
#   Ecosystem management
#   Rem: there is no 'post' method as management dict is automatically created
#        upon ecosystem creation
# ------------------------------------------------------------------------------
@router.get("/managements_available", response_model=list[ManagementInfo])
async def get_managements_available():
    return [
        {"name": management.name, "value": management.value}
        for management in gv.ManagementFlags
    ]


@router.get("/management", response_model=list[EcosystemManagementInfo])
async def get_ecosystems_management(
        *,
        ecosystems_id: Annotated[list[str] | None, Query(description=eids_desc)] = None,
        in_config: Annotated[bool | None, Query(description=in_config_desc)] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystems = await Ecosystem.get_multiple_by_id(
        session, ecosystems_id=ecosystems_id, in_config=in_config)
    response = [
        await ecosystem.get_functionalities(session)
        for ecosystem in ecosystems
    ]
    return response


@router.get("/u/{ecosystem_uid}/management",
            response_model=EcosystemManagementInfo)
async def get_ecosystem_management(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    response = await ecosystem.get_functionalities(session)
    return response


@router.put("/u/{ecosystem_uid}/management",
            status_code=status.HTTP_202_ACCEPTED,
            dependencies=[Depends(is_operator)])
async def update_ecosystem_management(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        payload: Annotated[
            EcosystemManagementUpdatePayload,
            Body(description="Updated information about the ecosystem management"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    management_dict = payload.model_dump(exclude_defaults=True)
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.update, "management", management_dict)
        return (
            f"Request to update the ecosystem '{ecosystem.name}'\' management "
            f"successfully sent to engine '{ecosystem.engine_uid}'",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send ecosystem' management update order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error msg: "
                f"`{e.__class__.__name__}: {e}`"
            ),
        )


# ------------------------------------------------------------------------------
#   Ecosystem light
#   Rem: there is no 'post' method as light info dict is automatically created
#        upon ecosystem creation
# ------------------------------------------------------------------------------
@router.get("/light", response_model=list[EcosystemLightInfo])
async def get_ecosystems_lighting(
        *,
        ecosystems_id: Annotated[list[str] | None, Query(description=eids_desc)] = None,
        in_config: Annotated[bool | None, Query(description=in_config_desc)] = None,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystems = await Ecosystem.get_multiple_by_id(
        session, ecosystems_id=ecosystems_id, in_config=in_config)
    response = []
    for ecosystem in ecosystems:
        lighting = await NycthemeralCycle.get(session, ecosystem_uid=ecosystem.uid)
        if lighting is not None:
            response.append(
                {
                    "uid": ecosystem.uid,
                    "name": ecosystem.name,
                    **lighting.to_dict()
                }
            )
    return response


@router.get("/u/{ecosystem_uid}/light", response_model=EcosystemLightInfo)
async def get_ecosystem_lighting(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    lighting = await NycthemeralCycle.get(session, ecosystem_uid=ecosystem.uid)
    if lighting is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No lighting found for ecosystem with uid '{ecosystem_uid}'"
        )
    response = {
        "uid": ecosystem.uid,
        "name": ecosystem.name,
        **lighting.to_dict()
    }
    return response


@router.put("/u/{ecosystem_uid}/light",
            status_code=status.HTTP_202_ACCEPTED,
            dependencies=[Depends(is_operator)])
async def update_ecosystem_lighting(
        ecosystem_uid: Annotated[str, Path(description=euid_desc)],
        payload: Annotated[
            NycthemeralCycleUpdatePayload,
            Body(description="Updated information about the ecosystem nycthemeral cycle"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    ecosystem = await ecosystem_or_abort(session, ecosystem_uid)
    lighting_dict = payload.model_dump(exclude_defaults=True)
    try:
        await emit_crud_event(
            ecosystem, gv.CrudAction.update, "nycthemeral_config", lighting_dict)
        return (
            f"Request to update the ecosystem '{ecosystem.name}'\' lighting "
            f"successfully sent to engine '{ecosystem.engine_uid}'"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Failed to send ecosystem' lighting update order to engine "
                f"for ecosystem '{ecosystem_uid}'. Error msg: `{e.__class__.__name__}: "
                f"{e}`"
            ),
        )
