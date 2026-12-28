from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from dispatcher import AsyncDispatcher
import gaia_validators as gv

from ouranos.core.database.models.gaia import CrudRequest, Ecosystem
from ouranos.core.dispatchers import DispatcherFactory


eids_desc = (
    "A list of ecosystem ids (either uids or names), or 'recent' or 'connected'")
euid_desc = "An ecosystem uid"
h_level_desc = (
    "The sensor_level at which the sensor gathers data. Leave empty for both")
in_config_desc = (
    "Select elements that are in use (True) or the ones that have been removed "
    "(False) from the current gaia ecosystems config files")


async def ecosystem_or_abort(
        session: AsyncSession,
        ecosystem_uid: str,
) -> Ecosystem:
    ecosystem = await Ecosystem.get(session, uid=ecosystem_uid)
    if ecosystem:
        return ecosystem
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="No ecosystem(s) found"
    )


async def emit_crud_event(
        session: AsyncSession,
        ecosystem: Ecosystem,
        action: gv.CrudAction,
        target: str,
        data: Any
) -> None:
    routing = gv.Route(engine_uid=ecosystem.engine_uid, ecosystem_uid=ecosystem.uid)
    await emit_crud_payload(session, gv.CrudPayload(
        routing=routing, action=action, target=target, kwargs=data))


async def emit_crud_payload(
        session: AsyncSession,
        crud_payload: gv.CrudPayload,
) -> None:
    """Send a crud request to the aggregator, which logs it and transfers it to
    Gaia. If the message broker is down, log it here for the aggregator to
    transfer it later, and abort with a 503."""
    payload: gv.CrudPayloadDict = crud_payload.model_dump()
    dispatcher: AsyncDispatcher = DispatcherFactory.get("application-internal")
    sent = await dispatcher.emit(
        event="crud", data=payload, namespace="aggregator-internal")  # ty: ignore[invalid-argument-type]  # TypedDict vs dict
    if sent:
        return
    await CrudRequest.log(session, payload, pending=True)
    # `get_session()` rolls back when an exception is raised: the request needs to
    #  be committed before
    await session.commit()
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=(
            "The message broker cannot be reached. The request has been saved and "
            "will be sent once Gaia is connected again: do not repeat it"
        )
    )
