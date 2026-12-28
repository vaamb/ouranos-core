import logging

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest
import pytest_asyncio

from ouranos import scheduler
from ouranos.aggregator.sky_watcher import (
    get_weather_data, SkyWatcher, WeatherAPIError)


API_KEY = "secret_api_key"


@pytest_asyncio.fixture(loop_scope="function")
async def weather_api(monkeypatch: pytest.MonkeyPatch):
    """Answer the weather requests locally, with the status and body wanted."""
    answer = {"status": 200, "text": "{}"}

    async def handler(_request: web.Request) -> web.Response:
        return web.Response(**answer)

    app = web.Application()
    app.router.add_get("/", handler)
    real_get = ClientSession.get

    async with TestServer(app) as server:
        def local_get(self: ClientSession, _url: str, **kwargs):
            return real_get(self, server.make_url("/"), **kwargs)

        monkeypatch.setattr(ClientSession, "get", local_get)
        # The canned weather data is used when testing: put the real request back
        monkeypatch.setattr(
            "ouranos.aggregator.sky_watcher.get_weather_test_data", get_weather_data)
        yield answer


@pytest.fixture
def sky_watcher(monkeypatch: pytest.MonkeyPatch) -> SkyWatcher:
    sky_watcher = SkyWatcher()
    monkeypatch.setattr(sky_watcher, "_API_key", API_KEY)
    return sky_watcher


@pytest.mark.asyncio
class TestWeatherErrors:
    @pytest.mark.parametrize("status, text", [
        (401, '{"cod": 401, "message": "Invalid API key"}'),
        (429, '{"cod": 429, "message": "Too many requests"}'),
        (500, "Internal server error"),
        (200, "<html>Log in to the wifi</html>"),
        (200, '{"unexpected": "data"}'),
        (200, '{"current": {"weather": []}, "hourly": [], "daily": []}'),
    ])
    async def test_get_weather_data_failure(
            self,
            weather_api: dict,
            sky_watcher: SkyWatcher,
            status: int,
            text: str,
    ):
        weather_api.update(status=status, text=text)

        with pytest.raises(WeatherAPIError):
            await get_weather_data(sky_watcher.coordinates, API_KEY)

    async def test_start_wrong_api_key(
            self,
            weather_api: dict,
            sky_watcher: SkyWatcher,
            caplog: pytest.LogCaptureFixture,
    ):
        """The sky watcher starts without the weather: the sun times don't depend
        on it, and it is fetched again later."""
        weather_api.update(status=401, text='{"cod": 401}')

        with caplog.at_level(logging.ERROR, logger="ouranos.aggregator"):
            await sky_watcher.start()
        try:
            assert sky_watcher.started
            assert scheduler.get_job("sky_watcher-weather") is not None
            assert len(await sky_watcher._aio_cache.get("sun_times")) == 7
        finally:
            await sky_watcher.stop()

        assert "status 401" in caplog.text
        # The key is sent in the url, which must not be logged
        assert API_KEY not in caplog.text
