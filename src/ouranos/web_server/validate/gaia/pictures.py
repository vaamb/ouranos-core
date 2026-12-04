from __future__ import annotations

from typing import Any

from ouranos.core.database.models.gaia import CameraPicture
from ouranos.core.validate.base import BaseModel
from ouranos.core.validate.utils import sqlalchemy_to_pydantic


CameraPictureInfo: Any = sqlalchemy_to_pydantic(
    CameraPicture,
    base=BaseModel,
    exclude=["dimension"],
    extra_fields={
        "dimension": (tuple, ...),
        "camera_name": (str, ...)
    },
)
