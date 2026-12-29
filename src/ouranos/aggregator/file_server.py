import asyncio
from asyncio import Future
from datetime import datetime
from logging import getLogger, Logger
from pathlib import Path
from typing import Any, TypedDict

from anyio.to_thread import run_sync
from sqlalchemy.exc import IntegrityError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette import status
from uvicorn import Config, Server

from gaia_validators.image import SerializableImage, SerializableImagePayload

from ouranos import current_app, db
from ouranos.core.config.consts import TOKEN_SUBS
from ouranos.core.utils import validate_uid
from ouranos.core.database.models.gaia import CameraPicture
from ouranos.core.dispatchers import DispatcherFactory
from ouranos.core.exceptions import TokenError
from ouranos.core.utils import json, Tokenizer


class UpdatedPictureInfo(TypedDict):
    camera_uid: str
    path: str
    timestamp: datetime


class JSONResponse(Response):
    # Customize based on fastapi.responses.ORJSONResponse

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return json.dumps(content)


class FileServer:
    def __init__(self):
        self.logger: Logger = getLogger("ouranos.aggregator.server")
        self.static_dir = current_app.static_dir
        self._image_max_size = 1 * 1024 * 1024
        transfer_method = current_app.config.get("GAIA_PICTURE_TRANSFER_METHOD", None)
        self._server_needed = transfer_method in ("http", "both")
        self._app: Starlette | None = None
        self._server: Server | None = None
        self._future: Future | None = None
        self.camera_dir: Path = Path(current_app.static_dir) / "camera_stream"
        self.internal_dispatcher = DispatcherFactory.get("aggregator-internal")

    @property
    def app(self) -> Starlette:
        if self._app is None:
            self._app = Starlette(routes=self.routes)
        return self._app

    @property
    def server(self) -> Server:
        if self._server is None:
            host: str = current_app.config["AGGREGATOR_HOST"]
            port: int = current_app.config["AGGREGATOR_PORT"]
            server_cfg = Config(
                app=self.app, host=host, port=port, log_config=None,
                server_header=False, date_header=False)
            self._server = Server(config=server_cfg)
        return self._server

    """Start stop logic"""
    @property
    def started(self) -> bool:
        return self._future is not None

    async def start(self):
        if self.started:
            raise Exception("File server already started")
        if not self._server_needed:
            self.logger.debug("The file server is not needed")
            return
        self.logger.info("Starting the file server")

        async def serve() -> None:
            try:
                await self.server.serve()
            except SystemExit as e:
                # uvicorn exits when it cannot start (e.g. its port is in use).
                # Convert it here: a `SystemExit` leaving a task stops the loop
                raise RuntimeError("The file server could not start") from e

        serve_task = self._future = asyncio.ensure_future(serve())
        # Wait for uvicorn to finish booting
        while not self.server.started:
            if serve_task.done():
                # It is not started after all, and can be started again
                self._future = None
                await serve_task
                raise RuntimeError("The file server stopped during startup")
            await asyncio.sleep(0.1)
        host = self.server.config.host
        port = self.server.config.port
        self.logger.info(f"File server running on http://{host}:{port}.")

    async def stop(self):
        if not self.started:
            raise Exception("Server not started")
        self.logger.info("Stopping the file server")
        self.server.should_exit = True
        await self.server._wait_tasks_to_complete()
        assert self._future is not None
        await self._future
        self._future = None

    """Starlette app logic"""
    @property
    def routes(self) -> list[Route]:
        return [
            Route("/upload_camera_image", self.upload_camera_image, methods=["POST"]),
            Route("/upload_camera_images", self.upload_camera_images, methods=["POST"]),
        ]

    @staticmethod
    def _check_token(request: Request) -> None:
        token = request.headers.get("token")
        try:
            if not token:
                raise TokenError
            claims = Tokenizer.loads(token)
            if not claims.get("sub") == TOKEN_SUBS.CAMERA_UPLOAD.value:
                raise TokenError
        except TokenError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token",
            )

    async def _process_image(self, image: SerializableImage) -> UpdatedPictureInfo:
        # Get information
        ecosystem_uid = image.metadata.pop("ecosystem_uid")
        # Validate the uids format so an attacker cannot write jpeg files in
        # arbitrary places
        validate_uid(ecosystem_uid, length=8)
        camera_uid = image.metadata.pop("camera_uid")
        validate_uid(camera_uid, length=16)
        timestamp = datetime.fromisoformat(image.metadata.pop("timestamp"))
        dir_path = self.camera_dir / f"{ecosystem_uid}"
        abs_path = dir_path / f"{camera_uid}.jpeg"
        rel_path = abs_path.relative_to(current_app.static_dir)
        # Check that the ecosystem and camera are known
        async with db.scoped_session() as session:
            try:
                await CameraPicture.update_or_create(
                    session,
                    ecosystem_uid=ecosystem_uid,
                    camera_uid=camera_uid,
                    values={
                        "path": str(rel_path),
                        "dimension": image.shape,
                        "depth": image.depth,
                        "timestamp": timestamp,
                        "other_metadata": image.metadata,
                    }
                )
            except IntegrityError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Ecosystem or camera unknown",
                )
        # Save image
        if image.is_compressed:
            image.uncompress(inplace=True)
        await run_sync(self._write_image, image, abs_path)
        # Return dict
        return {
            "camera_uid": camera_uid,
            "path": str(rel_path),
            "timestamp": timestamp,
        }

    @staticmethod
    def _write_image(image: SerializableImage, path: Path) -> None:
        if not path.parent.exists():
            path.parent.mkdir(parents=True)
        image.write(path)

    async def upload_camera_image(self, request: Request):
        # Check we have a valid token
        self._check_token(request)
        # Get the serialized image
        chunks = bytearray()
        async for chunk in request.stream():
            chunks.extend(chunk)
            if len(chunks) > self._image_max_size:
                return JSONResponse(
                    content={"detail": "Image too large"},
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
                )
        image = SerializableImage.deserialize(chunks)
        ecosystem_uid = image.metadata["ecosystem_uid"]
        updated_picture = await self._process_image(image)
        # Dispatch the data
        await self.internal_dispatcher.emit(
            "picture_arrays",
            data={
                "ecosystem_uid": ecosystem_uid,
                "updated_pictures": [updated_picture],
            }
        )
        # Return response
        return JSONResponse(content={"detail": "Image uploaded"})

    async def upload_camera_images(self, request: Request):
        # Check we have a valid token
        self._check_token(request)
        # Get the serialized image payload
        chunks = bytearray()
        async for chunk in request.stream():
            chunks.extend(chunk)
            if len(chunks) > self._image_max_size * 4:
                return JSONResponse(
                    content={"detail": "Images too large"},
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
                )
        images = SerializableImagePayload.deserialize(chunks)
        ecosystem_uid = images.uid
        data_to_dispatch = {
            "ecosystem_uid": ecosystem_uid,
            "updated_pictures": [],
        }
        for image in images.data:
            updated_picture = await self._process_image(image)
            data_to_dispatch["updated_pictures"].append(updated_picture)
        # Dispatch the data
        await self.internal_dispatcher.emit(
            "picture_arrays",
            data=data_to_dispatch
        )
        # Return response
        return JSONResponse(content={"detail": "Images uploaded"})
