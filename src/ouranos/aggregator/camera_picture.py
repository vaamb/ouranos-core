from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict

from anyio.to_thread import run_sync
import cv2
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from gaia_validators.image import SerializableImage

from ouranos import current_app
from ouranos.core.database.models.gaia import CameraPicture
from ouranos.core.utils import validate_uid


class UpdatedPictureInfo(TypedDict):
    camera_uid: str
    path: str
    timestamp: datetime


class UpdatedPictures(TypedDict):
    ecosystem_uid: str
    updated_pictures: list[UpdatedPictureInfo]


class InvalidPictureError(ValueError):
    """The picture received cannot be saved. The message is safe to be returned
    to the sender."""


def _write_image(image: SerializableImage, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.write(path)


async def save_camera_picture(
        session: AsyncSession,
        /,
        ecosystem_uid: str,
        image: SerializableImage,
        camera_dir: Path,
) -> UpdatedPictureInfo:
    """Log the info of a picture in the database and write it as a jpeg file.

    Use one session per picture: when an error is raised, the session needs to
    be rolled back.

    :raises InvalidPictureError: if the uids, the metadata or the image are
                                 malformed, or if the camera is unknown.
    """
    # Validate the uids format so an attacker cannot write jpeg files in
    # arbitrary places. This needs to remain before any use of the path
    try:
        validate_uid(ecosystem_uid, length=8)
        camera_uid: str = image.metadata.pop("camera_uid")
        validate_uid(camera_uid, length=16)
        timestamp = datetime.fromisoformat(
            image.metadata.pop("timestamp")).astimezone(timezone.utc)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as e:
        raise InvalidPictureError("Invalid uid or metadata") from e
    abs_path = camera_dir / ecosystem_uid / f"{camera_uid}.jpeg"
    rel_path = str(abs_path.relative_to(current_app.static_dir))
    # Uncompress first, not to hold the transaction open in the meantime
    if image.is_compressed:
        try:
            image = await run_sync(image.uncompress)
        except (cv2.error, RuntimeError) as e:
            raise InvalidPictureError("Invalid image") from e
    values = {
        "path": rel_path,
        # A compressed image has the shape of its buffer, not of the picture
        "dimension": image.shape,
        "depth": image.depth,
        "timestamp": timestamp,
        "other_metadata": image.metadata,
    }
    try:
        await CameraPicture.update_or_create(
            session, ecosystem_uid=ecosystem_uid, camera_uid=camera_uid, values=values)
    except IntegrityError as e:
        raise InvalidPictureError("Ecosystem or camera unknown") from e
    try:
        await run_sync(_write_image, image, abs_path)
    except cv2.error as e:
        raise InvalidPictureError("Invalid image") from e
    return {
        "camera_uid": camera_uid,
        "path": rel_path,
        "timestamp": timestamp,
    }
