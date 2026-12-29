import asyncio
import logging
import socket

from aiohttp import ClientConnectionError
import pytest

from ouranos.aggregator.main import Aggregator
from ouranos.aggregator.sky_watcher import get_weather_data
from ouranos.core.config import ConfigDict
from ouranos.core.dispatchers import DispatcherFactory
from ouranos.core.globals import scheduler


COMPONENTS_JOBS = {"archiver", "sky_watcher-weather", "sky_watcher-sun_times"}


def scheduled_jobs() -> set[str]:
    return {job.id for job in scheduler.get_jobs()}


async def is_listening(config: ConfigDict) -> bool:
    """Whether something accepts connections on the file server's address."""
    try:
        _, writer = await asyncio.open_connection(
            config["AGGREGATOR_HOST"], config["AGGREGATOR_PORT"])
    except OSError:
        return False
    writer.close()
    await writer.wait_closed()
    return True


@pytest.fixture(autouse=True)
def fresh_dispatchers(monkeypatch: pytest.MonkeyPatch):
    # The factory caches the dispatchers, but an in-memory one cannot be reused
    # by another test: its queue is bound to the event loop that first used it
    monkeypatch.setattr(DispatcherFactory, "_DispatcherFactory__dispatchers", {})


@pytest.mark.asyncio
class TestAggregator:
    async def test_lifecycle(self, config: ConfigDict):
        """Test the complete lifecycle of an Aggregator instance.

        Verifies:
        - Proper initialization of the functionality
        - Successful startup sequence (initialize → startup)
        - Proper shutdown sequence (shutdown → post_shutdown)
        - Error handling for double startup/shutdown attempts
        """

        aggregator = Aggregator(config)

        # Ensure dispatcher-related properties raise after initialization
        with pytest.raises(RuntimeError):
            assert aggregator.gaia_dispatcher
        with pytest.raises(RuntimeError):
            assert aggregator.stream_dispatcher
        with pytest.raises(RuntimeError):
            assert aggregator.internal_dispatcher
        with pytest.raises(RuntimeError):
            assert aggregator.event_handler

        # Test complete_startup
        await aggregator.complete_startup()
        assert aggregator.started
        assert aggregator.common_resources_state.used_by == 1

        # Ensure dispatcher-related properties are now valid
        assert aggregator.gaia_dispatcher is not None
        assert aggregator.stream_dispatcher is not None
        assert aggregator.internal_dispatcher is not None
        assert aggregator.event_handler is not None

        # Test double startup
        with pytest.raises(RuntimeError):
            await aggregator.complete_startup()

        # Test complete_shutdown
        await aggregator.complete_shutdown()
        assert not aggregator.started
        assert aggregator.common_resources_state.used_by == 0

        # Ensure dispatcher-related properties raise after shutdown
        with pytest.raises(RuntimeError):
            assert aggregator.gaia_dispatcher
        with pytest.raises(RuntimeError):
            assert aggregator.stream_dispatcher
        with pytest.raises(RuntimeError):
            assert aggregator.internal_dispatcher
        with pytest.raises(RuntimeError):
            assert aggregator.event_handler

        # Test double shutdown
        with pytest.raises(RuntimeError):
            await aggregator.complete_shutdown()

    async def test_shutdown_failing_component(
            self,
            config: ConfigDict,
            monkeypatch: pytest.MonkeyPatch,
    ):
        """A component failing to stop must not prevent the others from stopping."""
        aggregator = Aggregator(config)
        await aggregator.complete_startup()
        dispatchers = (
            aggregator.gaia_dispatcher,
            aggregator.internal_dispatcher,
            aggregator.stream_dispatcher,
        )

        async def failing_stop() -> None:
            raise RuntimeError("Archiver failed to stop")

        monkeypatch.setattr(aggregator.archiver, "stop", failing_stop)

        await aggregator.complete_shutdown()
        assert not aggregator.started
        # The dispatchers, stopped after the archiver, are stopped nonetheless
        assert not any(dispatcher.running for dispatcher in dispatchers)
        assert scheduler.get_job("log_sensors_data_and_alarms") is None

    async def test_startup_starts_components(self, config: ConfigDict):
        """The archiver, the sky watcher and the file server live and die with
        the aggregator.

        They are checked from the outside (jobs scheduled, port listening), as
        this is what makes them useful.
        """
        aggregator = Aggregator(config)
        assert not await is_listening(config)

        await asyncio.wait_for(aggregator.complete_startup(), timeout=10)
        try:
            assert COMPONENTS_JOBS <= scheduled_jobs()
            assert aggregator.sky_watcher.started
            assert aggregator.file_server.started
            assert await is_listening(config)
        finally:
            await aggregator.complete_shutdown()

        assert not COMPONENTS_JOBS & scheduled_jobs()  # No overlap between scheduled jobs and aggregator jobs
        assert not aggregator.sky_watcher.started
        assert not aggregator.file_server.started
        assert not await is_listening(config)

    async def test_startup_weather_api_unreachable(
            self,
            config: ConfigDict,
            monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture,
    ):
        """Without internet, the sky watcher starts nonetheless: the sun times are
        computed locally, and the weather is fetched again later."""
        def unreachable(*args, **kwargs):
            raise ClientConnectionError("Network is unreachable")

        # The canned weather data is used when testing: put the real request back
        monkeypatch.setattr(
            "ouranos.aggregator.sky_watcher.get_weather_test_data", get_weather_data)
        monkeypatch.setattr(
            "ouranos.aggregator.sky_watcher.ClientSession.get", unreachable)
        aggregator = Aggregator(config)

        with caplog.at_level(logging.ERROR, logger="ouranos.aggregator"):
            await asyncio.wait_for(aggregator.complete_startup(), timeout=10)
        try:
            assert "could not update weather data" in caplog.text
            assert aggregator.sky_watcher.started
            cache = aggregator.sky_watcher._aio_cache
            assert await cache.get("weather_currently", None) is None
            assert len(await cache.get("sun_times")) == 7
            # The job that will try again
            assert "sky_watcher-weather" in scheduled_jobs()
        finally:
            await aggregator.complete_shutdown()

    @pytest.mark.parametrize("failing", ["archiver", "sky_watcher", "file_server"])
    async def test_startup_failing_component(
            self,
            config: ConfigDict,
            monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture,
            failing: str,
    ):
        """A component failing to start is logged and skipped: receiving Gaia's
        data matters more than any of them."""
        async def failing_start() -> None:
            raise RuntimeError("Component failed to start")

        aggregator = Aggregator(config)
        monkeypatch.setattr(getattr(aggregator, failing), "start", failing_start)

        with caplog.at_level(logging.ERROR, logger="ouranos.aggregator"):
            await asyncio.wait_for(aggregator.complete_startup(), timeout=10)
        try:
            assert "Component failed to start" in caplog.text
            assert aggregator.started
            # Gaia's data is still logged ...
            assert "log_sensors_data_and_alarms" in scheduled_jobs()
            # ... and the other components are running
            running = {
                "archiver": "archiver" in scheduled_jobs(),
                "sky_watcher": aggregator.sky_watcher.started,
                "file_server": aggregator.file_server.started,
            }
            assert running == {name: name != failing for name in running}
        finally:
            await aggregator.complete_shutdown()
        # Nor is the shutdown disturbed by the component that never started
        assert "Error while stopping" not in caplog.text

    async def test_startup_file_server_port_in_use(self, config: ConfigDict):
        """The likeliest failure, for real: another program uses the port of the
        file server."""
        aggregator = Aggregator(config)
        address = (config["AGGREGATOR_HOST"], config["AGGREGATOR_PORT"])

        with socket.create_server(address):
            await asyncio.wait_for(aggregator.complete_startup(), timeout=10)
            try:
                assert aggregator.started
                assert not aggregator.file_server.started
                assert aggregator.sky_watcher.started
            finally:
                await aggregator.complete_shutdown()
