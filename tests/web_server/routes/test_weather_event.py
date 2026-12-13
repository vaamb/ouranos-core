from fastapi.testclient import TestClient

import gaia_validators as gv

from ouranos import json

import tests.data.gaia as g_data
from tests.utils import MockAsyncDispatcher
from tests.class_fixtures import ClimateAware, UsersAware


# ------------------------------------------------------------------------------
#   Weather events
# ------------------------------------------------------------------------------
class TestWeatherEventEcosystem(ClimateAware, UsersAware):
    def test_get_multiple(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/weather_event")
        assert response.status_code == 200

        data = json.loads(response.text)[0]
        assert data["uid"] == g_data.ecosystem_uid
        events = data["weather_events"]
        assert len(events) == 1
        event = events[0]
        assert event["parameter"] == g_data.weather["parameter"]
        assert event["pattern"] == g_data.weather["pattern"]
        assert event["duration"] == g_data.weather["duration"]
        assert event["level"] == g_data.weather["level"]
        assert event["linked_actuator_group"] == g_data.weather["linked_actuator_group"]

    def test_get(self, client: TestClient):
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["uid"] == g_data.ecosystem_uid
        events = data["weather_events"]
        assert len(events) == 1
        event = events[0]
        assert event["parameter"] == g_data.weather["parameter"]
        assert event["pattern"] == g_data.weather["pattern"]
        assert event["duration"] == g_data.weather["duration"]
        assert event["level"] == g_data.weather["level"]
        assert event["linked_actuator_group"] == g_data.weather["linked_actuator_group"]

    def test_get_failure_wrong_ecosystem(self, client: TestClient):
        response = client.get(
            "/api/gaia/ecosystem/u/wrong_uid/weather_event")
        assert response.status_code == 404

    def test_create_failure_not_operator(self, client_user: TestClient):
        response = client_user.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u")
        assert response.status_code == 403

    def test_create_failure_payload(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u")
        assert response.status_code == 422

    def test_create_failure_wrong_ecosystem(self, client_operator: TestClient):
        payload = g_data.weather.copy()
        payload["parameter"] = "rain"
        response = client_operator.post(
            "/api/gaia/ecosystem/u/wrong_uid/weather_event/u",
            json=payload,
        )
        assert response.status_code == 404

    def test_create_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        payload = g_data.weather.copy()
        payload["parameter"] = "rain"

        response = client_operator.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        data = dispatched["data"]
        assert data["routing"]["engine_uid"] == g_data.engine_uid
        assert data["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert data["action"] == gv.CrudAction.create
        assert data["target"] == "weather_event"
        assert data["kwargs"]["parameter"] == payload["parameter"]
        assert data["kwargs"]["pattern"] == payload["pattern"]
        assert data["kwargs"]["duration"] == payload["duration"]
        assert data["kwargs"]["level"] == payload["level"]
        assert data["kwargs"]["linked_actuator_group"] == payload["linked_actuator_group"]

    def test_create_default_actuator_group(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        # Gaia must receive the `<DEFAULT>` token, `None` would unlink the group
        payload = g_data.weather.copy()
        payload["parameter"] = "rain"
        del payload["linked_actuator_group"]

        response = client_operator.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u",
            json=payload,
        )
        assert response.status_code == 202

        kwargs = mock_dispatcher.emit_store[0]["data"]["kwargs"]
        assert kwargs["linked_actuator_group"] == gv.DEFAULT_TOKEN


class TestWeatherEventUnique(ClimateAware, UsersAware):
    def test_get(self, client: TestClient):
        parameter = g_data.weather["parameter"]
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/{parameter}"
        )
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["parameter"] == g_data.weather["parameter"]
        assert data["pattern"] == g_data.weather["pattern"]
        assert data["duration"] == g_data.weather["duration"]
        assert data["level"] == g_data.weather["level"]
        assert data["linked_actuator_group"] == g_data.weather["linked_actuator_group"]

    def test_get_failure_wrong_ecosystem(self, client: TestClient):
        response = client.get(
            "/api/gaia/ecosystem/u/wrong_uid/weather_event/u/rain")
        assert response.status_code == 404

    def test_get_failure_not_found(self, client: TestClient):
        # 'fog' is a valid weather parameter but is not seeded
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/fog")
        assert response.status_code == 404

    def test_update_failure_not_operator(self, client_user: TestClient):
        response = client_user.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/rain")
        assert response.status_code == 403

    def test_update_failure_payload(self, client_operator: TestClient):
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/rain")
        assert response.status_code == 422

    def test_update_failure_not_found(self, client_operator: TestClient):
        # 'fog' is a valid weather parameter but is not seeded
        payload = g_data.weather.copy()
        del payload["parameter"]
        payload["duration"] = 42.0
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/fog",
            json=payload,
        )
        assert response.status_code == 404

    def test_update_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        parameter = "rain"
        payload = g_data.weather.copy()
        del payload["parameter"]
        payload["duration"] = 42.0
        payload["linked_actuator_group"] = gv.DEFAULT_TOKEN

        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/{parameter}",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        data = dispatched["data"]
        assert data["routing"]["engine_uid"] == g_data.engine_uid
        assert data["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert data["action"] == gv.CrudAction.update
        assert data["target"] == "weather_event"
        assert data["kwargs"]["parameter"] == parameter
        assert data["kwargs"]["pattern"] == payload["pattern"]
        assert data["kwargs"]["duration"] == payload["duration"]
        assert data["kwargs"]["level"] == payload["level"]
        assert data["kwargs"]["linked_actuator_group"] == payload["linked_actuator_group"]

    def test_delete_failure_anon(self, client: TestClient):
        response = client.delete(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/temperature")
        assert response.status_code == 403

    def test_delete_failure_not_found(self, client_operator: TestClient):
        # 'fog' is a valid weather parameter but is not seeded
        response = client_operator.delete(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/fog")
        assert response.status_code == 404

    def test_delete_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        parameter = g_data.weather["parameter"]
        response = client_operator.delete(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/{parameter}")
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        data = dispatched["data"]
        assert data["routing"]["engine_uid"] == g_data.engine_uid
        assert data["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert data["action"] == gv.CrudAction.delete
        assert data["target"] == "weather_event"
        assert data["kwargs"]["parameter"] == parameter
