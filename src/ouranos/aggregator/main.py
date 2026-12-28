from __future__ import annotations

import typing as t
from typing import Protocol

from ouranos.aggregator.archiver import Archiver
from ouranos.aggregator.events import GaiaEvents
from ouranos.aggregator.file_server import FileServer
from ouranos.aggregator.sky_watcher import SkyWatcher
from ouranos.core.config import ConfigDict
from ouranos.core.dispatchers import DispatcherFactory
from ouranos.core.globals import scheduler
from ouranos.core.utils import format_error
from ouranos.sdk import Functionality, Plugin

if t.TYPE_CHECKING:
    from dispatcher import AsyncDispatcher


class CanStart(Protocol):
    async def start(self) -> None: ...


class CanStop(Protocol):
    async def stop(self) -> None: ...


class Aggregator(Functionality):
    def __init__(
            self,
            config: ConfigDict,
            **kwargs
    ) -> None:
        """The Gaia data aggregator.
        This functionality collects data from, and sends instructions to Gaia
        instances. It works using a message queue such as RabbitMQ (the
        recommended way) via a custom events' dispatcher.

        :param config_profile: The configuration profile to provide. Either a
        `BaseConfig` or its subclass, a str corresponding to a profile name
        accessible in a `config.py` file, or None to take the default profile.
        :param config_override: A dictionary containing some overriding
        parameters for the configuration.
        :param kwargs: Other parameters to pass to the base class.
        """
        super().__init__(config, **kwargs)
        gaia_broker_uri: str = self.config["GAIA_COMMUNICATION_URL"]
        if not self._check_broker_protocol(gaia_broker_uri, {"amqp", "redis"}):
            raise ValueError(
                "'GAIA_COMMUNICATION_URL' is not set to a supported protocol, "
                "choose from 'amqp://' or 'redis://'")
        self._gaia_dispatcher = None
        self._internal_dispatcher = None
        self._stream_dispatcher = None
        self._event_handler = None
        self.archiver = Archiver()
        self.sky_watcher = SkyWatcher()
        self.file_server = FileServer()

    @property
    def gaia_dispatcher(self) -> AsyncDispatcher :
        if self._gaia_dispatcher is None:
            raise RuntimeError("'broker' is defined at startup")
        return self._gaia_dispatcher

    @gaia_dispatcher.setter
    def gaia_dispatcher(
            self,
            broker: AsyncDispatcher | None
    ) -> None:
        self._gaia_dispatcher = broker

    @property
    def internal_dispatcher(self) -> AsyncDispatcher:
        if self._internal_dispatcher is None:
            raise RuntimeError("'broker' is defined at startup")
        return self._internal_dispatcher

    @internal_dispatcher.setter
    def internal_dispatcher(
            self,
            broker: AsyncDispatcher | None
    ) -> None:
        self._internal_dispatcher = broker

    @property
    def stream_dispatcher(self) -> AsyncDispatcher:
        if self._stream_dispatcher is None:
            raise RuntimeError("'stream_broker' is defined at startup")
        return self._stream_dispatcher

    @stream_dispatcher.setter
    def stream_dispatcher(
            self,
            broker: AsyncDispatcher | None
    ) -> None:
        self._stream_dispatcher = broker

    @property
    def event_handler(self) -> GaiaEvents:
        if self._event_handler is None:
            raise RuntimeError("'event_handler' is defined at startup")
        return self._event_handler

    @event_handler.setter
    def event_handler(
            self,
            event_handler: GaiaEvents | None
    ) -> None:
        self._event_handler = event_handler

    @staticmethod
    def _check_broker_protocol(broker_uri: str, choices: set) -> bool:
        protocol: str | None
        try:
            protocol = broker_uri[:broker_uri.index("://")]
        except ValueError:
            protocol = None
        if protocol in choices:
            return True
        return False

    async def initialize(self) -> None:
        self._init_gaia_events_handling()

    def _init_gaia_events_handling(self) -> None:
        # Get the dispatcher and the event handler
        self.gaia_dispatcher = DispatcherFactory.get("aggregator")
        # Create and register Gaia events handler
        self.event_handler = GaiaEvents(aggregator=self)
        self.gaia_dispatcher.register_event_handler(self.event_handler)
        # Create or get the dispatcher used for internal communication
        self.internal_dispatcher = DispatcherFactory.get("aggregator-internal")
        self.event_handler.internal_dispatcher = self.internal_dispatcher
        # Create or get the dispatcher used for short-lived messages
        self.stream_dispatcher = DispatcherFactory.get("aggregator-stream")
        self.event_handler.stream_dispatcher = self.stream_dispatcher

    async def start_gaia_events_dispatcher(self) -> None:
        await self.gaia_dispatcher.start(retry=True, block=False)
        await self.event_handler.internal_dispatcher.start(retry=True, block=False)
        await self.event_handler.stream_dispatcher.start(retry=True, block=False)
        scheduler.add_job(
            self.event_handler.log_sensors_data_and_alarms,
            id="log_sensors_data_and_alarms", trigger="cron", minute="*",
            misfire_grace_time=10
        )

    async def startup(self) -> None:
        await self.start_gaia_events_dispatcher()
        # Gaia's data can be collected without the following components: if one
        # fails, log it and carry on without it
        await self._start_component("archiver", self.archiver)
        await self._start_component("sky watcher", self.sky_watcher)
        await self._start_component("file server", self.file_server)

    async def _start_component(self, name: str, component: CanStart) -> None:
        try:
            await component.start()
        except Exception as e:
            self.logger.error(
                f"Error while starting the {name}. {format_error(e)}", exc_info=e)

    async def _stop_component(self, name: str, component: CanStop) -> None:
        try:
            await component.stop()
        except Exception as e:
            self.logger.error(
                f"Error while stopping the {name}. {format_error(e)}", exc_info=e)

    async def shutdown(self) -> None:
        # Stop each component one by one, so that if one fails, it doesn't leave
        # the following ones running
        if scheduler.get_job("log_sensors_data_and_alarms"):
            scheduler.remove_job("log_sensors_data_and_alarms")
        if self.file_server.started:
            await self._stop_component("file server", self.file_server)
        if self.sky_watcher.started:
            await self._stop_component("sky watcher", self.sky_watcher)
        if scheduler.get_job("archiver"):
            await self._stop_component("archiver", self.archiver)
        dispatchers = {
            "Gaia dispatcher": self._gaia_dispatcher,
            "internal dispatcher": self._internal_dispatcher,
            "stream dispatcher": self._stream_dispatcher,
        }
        for name, dispatcher in dispatchers.items():
            if dispatcher is not None and dispatcher.running:
                await self._stop_component(name, dispatcher)

    async def post_shutdown(self) -> None:
        self._gaia_dispatcher = None
        self._internal_dispatcher = None
        self._stream_dispatcher = None
        self._event_handler = None


aggregator_plugin = Plugin(
    Aggregator,
    contract_versions={},  # Provides gaia contract. Validation is done during engine registration
    description="""Launch Ouranos' Aggregator

    The Aggregator is the main data entry point from Gaia's instances. It
    receives all the environmental data and logs in into a database that can be
    searched by other functionalities
    """,
)
