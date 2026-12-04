from typing import Any

from pydantic import Field

from ouranos.core.database.models.gaia import CrudRequest, Engine
from ouranos.core.validate.base import BaseModel
from ouranos.core.validate.utils import sqlalchemy_to_pydantic


class EcosystemSummary(BaseModel):
    uid: str
    name: str


EngineInfo: Any = sqlalchemy_to_pydantic(
    Engine,
    base=BaseModel,
    extra_fields={
        "connected": (bool, ...),
        "ecosystems": (list[EcosystemSummary], Field(validation_alias="ecosystems_in_config"))
    }
)


CrudRequestInfo: Any = sqlalchemy_to_pydantic(
    CrudRequest,
    base=BaseModel,
    extra_fields={
        "completed": (bool, ...),
    }
)
