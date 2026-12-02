from datetime import datetime, time

from fastapi.testclient import TestClient
import pytest

import gaia_validators as gv

from ouranos import json
from ouranos.core.database.models.gaia import Ecosystem, Engine

import tests.data.gaia as g_data
from tests.utils import MockAsyncDispatcher
from tests.class_fixtures import (
    ActuatorsAware, EcosystemAware, ClimateAware, UsersAware)


# ------------------------------------------------------------------------------
#   Base ecosystem info
# ------------------------------------------------------------------------------
class TestEcosystem(EcosystemAware, UsersAware):
    @pytest.mark.asyncio
    async def test_engine_relationship(self, client: TestClient, db):
        async with db.scoped_session() as session:
            engines = await Engine.get_multiple_by_id(session, engines_id=None)
            ecosystems = await Ecosystem.get_multiple_by_id(
                session, ecosystems_id=None)
            assert len(engines) == 1
            assert len(ecosystems) == 1
            assert len(engines[0].ecosystems) == 1
            assert ecosystems[0].engine.uid == engines[0].uid
            assert engines[0].ecosystems[0].uid == ecosystems[0].uid

    def test_get_multiple(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem")
        assert response.status_code == 200

        data = json.loads(response.text)[0]
        assert data["uid"] == g_data.ecosystem_uid
        assert data["name"] == g_data.ecosystem_name
        assert data["engine_uid"] == g_data.engine_uid
        assert data["status"] == g_data.ecosystem_dict["status"]
        assert datetime.fromisoformat(data["registration_date"]) == \
               g_data.ecosystem_dict["registration_date"]

    def test_create_failure_not_operator(self, client_user: TestClient):
        response = client_user.post("/api/gaia/ecosystem/u")
        assert response.status_code == 403

    def test_create_failure_payload(self, client_operator: TestClient):
        response = client_operator.post("/api/gaia/ecosystem/u")
        assert response.status_code == 422

    def test_create_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        payload = {
            "name": "NewEcosystem",
            "engine_uid": g_data.engine_uid,
        }
        response = client_operator.post(
            "/api/gaia/ecosystem/u",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] is None
        assert dispatched["data"]["action"] == gv.CrudAction.create
        assert dispatched["data"]["target"] == "ecosystem"
        assert dispatched["data"]["kwargs"]["name"] == payload["name"]

    def test_get(self, client: TestClient):
        response = client.get(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["uid"] == g_data.ecosystem_uid
        assert data["name"] == g_data.ecosystem_name
        assert data["engine_uid"] == g_data.engine_uid
        assert data["status"] == g_data.ecosystem_dict["status"]
        assert datetime.fromisoformat(data["registration_date"]) == \
               g_data.ecosystem_dict["registration_date"]

    def test_get_failure_wrong_id(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/u/wrong_id")
        assert response.status_code == 404

    def test_update_failure_not_operator(self, client_user: TestClient):
        response = client_user.put(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}")
        assert response.status_code == 403

    def test_update_failure_payload(self, client_operator: TestClient):
        response = client_operator.put(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}")
        assert response.status_code == 422

    def test_update_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        payload = {
            "name": "UpdatedEcosystem",
        }
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.update
        assert dispatched["data"]["target"] == "ecosystem"
        assert dispatched["data"]["kwargs"]["name"] == payload["name"]

    def test_delete_failure_anon(self, client: TestClient):
        response = client.delete(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}")
        assert response.status_code == 403

    def test_delete_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        response = client_operator.delete(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}")
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.delete
        assert dispatched["data"]["target"] == "ecosystem"
        assert dispatched["data"]["kwargs"]["ecosystem_id"] == g_data.ecosystem_uid


# ------------------------------------------------------------------------------
#   Ecosystem management
# ------------------------------------------------------------------------------
class TestEcosystemManagement(EcosystemAware, UsersAware):
    def test_get_managements_available(self,client: TestClient):
        response = client.get("/api/gaia/ecosystem/managements_available")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert len(data) == len([m for m in gv.ManagementFlags])

    def test_get_multiple(self,client: TestClient):
        response = client.get("/api/gaia/ecosystem/management")
        assert response.status_code == 200

        data = json.loads(response.text)[0]
        for management, value in g_data.management_data.items():
            if data.get(management):
                assert data[0][management] == value
        assert not data["ecosystem_data"]
        assert not data["environment_data"]
        assert not data["plants_data"]
        assert not data["recent_picture"]

    def test_get(self,client: TestClient):
        response = client.get(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/management")
        assert response.status_code == 200

        data = json.loads(response.text)
        for management, value in g_data.management_data.items():
            if data.get(management):
                assert data[0][management] == value
        assert not data["ecosystem_data"]
        assert not data["environment_data"]
        assert not data["plants_data"]
        assert not data["recent_picture"]

    def test_get_failure_wrong_ecosystem(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/u/wrong_uid/management")
        assert response.status_code == 404

    def test_update_failure_not_operator(self,client_user: TestClient):
        response = client_user.put(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/management")
        assert response.status_code == 403

    def test_update_failure_payload(self,client_operator: TestClient):
        response = client_operator.put(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/management")
        assert response.status_code == 422

    def test_update_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        payload = g_data.management_data.copy()
        payload.update({
            "sensors": False,
            "pictures": True,
        })

        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/management",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.update
        assert dispatched["data"]["target"] == "management"
        assert dispatched["data"]["kwargs"]["pictures"] == payload["pictures"]


# ------------------------------------------------------------------------------
#   Ecosystem light
# ------------------------------------------------------------------------------
class TestEcosystemLight(ClimateAware, UsersAware):
    def test_get_multiple(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/light")
        assert response.status_code == 200

        data = json.loads(response.text)[0]

        assert data["span"] == g_data.sky["span"].name
        assert data["lighting"] == g_data.sky["lighting"].name
        assert data["target"] is None
        assert time.fromisoformat(data["day"]) == g_data.sky["day"]
        assert time.fromisoformat(data["night"]) == g_data.sky["night"]
        assert time.fromisoformat(data["morning_start"]) == g_data.light_data["morning_start"]
        assert time.fromisoformat(data["morning_end"]) == g_data.light_data["morning_end"]
        assert time.fromisoformat(data["evening_start"]) == g_data.light_data["evening_start"]
        assert time.fromisoformat(data["evening_end"]) == g_data.light_data["evening_end"]

    def test_get(self, client: TestClient):
        response = client.get(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/light")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["span"] == g_data.sky["span"].name
        assert data["lighting"] == g_data.sky["lighting"].name
        assert data["target"] is None
        assert time.fromisoformat(data["day"]) == g_data.sky["day"]
        assert time.fromisoformat(data["night"]) == g_data.sky["night"]
        assert time.fromisoformat(data["morning_start"]) == g_data.light_data["morning_start"]
        assert time.fromisoformat(data["morning_end"]) == g_data.light_data["morning_end"]
        assert time.fromisoformat(data["evening_start"]) == g_data.light_data["evening_start"]
        assert time.fromisoformat(data["evening_end"]) == g_data.light_data["evening_end"]

    def test_get_failure_wrong_ecosystem(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/u/wrong_uid/light")
        assert response.status_code == 404

    def test_update_failure_not_operator(self, client_user: TestClient):
        response = client_user.put(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/light")
        assert response.status_code == 403

    def test_update_failure_payload(self, client_operator: TestClient):
        response = client_operator.put(f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/light")
        assert response.status_code == 422

    def test_update_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        payload = {"lighting": "elongate"}

        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/light",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.update
        assert dispatched["data"]["target"] == "nycthemeral_config"
        assert dispatched["data"]["kwargs"]["lighting"] == gv.LightingMethod[payload["lighting"]]


# ------------------------------------------------------------------------------
#   Ecosystem environment parameters
# ------------------------------------------------------------------------------
class TestEnvironmentParameterEcosystem(ClimateAware, UsersAware):
    def test_get_multiple(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/environment_parameter")
        assert response.status_code == 200

        data = json.loads(response.text)[0]
        assert data["uid"] == g_data.ecosystem_uid
        parameter_1 = data["environment_parameters"][0]
        assert parameter_1["parameter"] == g_data.climate["parameter"]
        assert parameter_1["day"] == g_data.climate["day"]
        assert parameter_1["night"] == g_data.climate["night"]
        assert parameter_1["hysteresis"] == g_data.climate["hysteresis"]

    def test_get(self, client: TestClient):
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["uid"] == g_data.ecosystem_uid
        parameter_1 = data["environment_parameters"][0]
        assert parameter_1["day"] == g_data.climate["day"]
        assert parameter_1["night"] == g_data.climate["night"]
        assert parameter_1["hysteresis"] == g_data.climate["hysteresis"]
        assert parameter_1["alarm"] == g_data.climate["alarm"]
        assert parameter_1["linked_actuator_group_increase"] == \
               g_data.climate["linked_actuators"]["increase"]
        assert parameter_1["linked_actuator_group_decrease"] == \
               g_data.climate["linked_actuators"]["decrease"]
        assert parameter_1["linked_measure"] == g_data.climate["linked_measure"]

    def test_get_failure_wrong_ecosystem(self, client: TestClient):
        response = client.get(
            "/api/gaia/ecosystem/u/wrong_uid/environment_parameter")
        assert response.status_code == 404

    def test_create_failure_not_operator(self, client_user: TestClient):
        response = client_user.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u")
        assert response.status_code == 403

    def test_create_failure_payload(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u")
        assert response.status_code == 422

    def test_create_failure_wrong_ecosystem(self, client_operator: TestClient):
        payload = g_data.climate.copy()
        payload["parameter"] = "humidity"
        response = client_operator.post(
            "/api/gaia/ecosystem/u/wrong_uid/environment_parameter/u",
            json=payload,
        )
        assert response.status_code == 404

    def test_create_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        payload = g_data.climate.copy()
        payload["parameter"] = "humidity"

        response = client_operator.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.create
        assert dispatched["data"]["target"] == "environment_parameter"
        assert dispatched["data"]["kwargs"]["parameter"] == payload["parameter"]
        assert dispatched["data"]["kwargs"]["day"] == payload["day"]


class TestEnvironmentParameterUnique(ClimateAware, UsersAware):
    def test_get_unique(self, client: TestClient):
        parameter = g_data.climate["parameter"]
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/"
            f"u/{parameter}"
        )
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["parameter"] == g_data.climate["parameter"]
        assert data["day"] == g_data.climate["day"]
        assert data["night"] == g_data.climate["night"]
        assert data["hysteresis"] == g_data.climate["hysteresis"]

    def test_get_failure_wrong_ecosystem(self, client: TestClient):
        response = client.get(
            "/api/gaia/ecosystem/u/wrong_uid/environment_parameter/u/temperature")
        assert response.status_code == 404

    def test_get_failure_not_found(self, client: TestClient):
        # 'humidity' is a valid climate parameter but is not seeded
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u/humidity")
        assert response.status_code == 404

    def test_update_failure_not_operator(self, client_user: TestClient):
        response = client_user.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u/temperature")
        assert response.status_code == 403

    def test_update_failure_payload(self, client_operator: TestClient):
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u/temperature")
        assert response.status_code == 422

    def test_update_failure_not_found(self, client_operator: TestClient):
        # 'humidity' is a valid climate parameter but is not seeded
        payload = g_data.climate.copy()
        del payload["parameter"]
        payload["day"] = 37.0
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u/humidity",
            json=payload,
        )
        assert response.status_code == 404

    def test_update_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        parameter = "temperature"
        payload = g_data.climate.copy()
        del payload["parameter"]
        payload["day"] = 37.0

        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/"
            f"u/{parameter}",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.update
        assert dispatched["data"]["target"] == "environment_parameter"
        assert dispatched["data"]["kwargs"]["parameter"] == parameter
        assert dispatched["data"]["kwargs"]["day"] == payload["day"]

    def test_delete_failure_anon(self, client: TestClient):
        response = client.delete(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u/temperature")
        assert response.status_code == 403

    def test_delete_failure_not_found(self, client_operator: TestClient):
        # 'humidity' is a valid climate parameter but is not seeded
        response = client_operator.delete(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u/humidity")
        assert response.status_code == 404

    def test_delete_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        parameter = "temperature"
        response = client_operator.delete(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u/{parameter}")
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.delete
        assert dispatched["data"]["target"] == "environment_parameter"
        assert dispatched["data"]["kwargs"]["parameter"] == parameter


# ------------------------------------------------------------------------------
#   Weather events
# ------------------------------------------------------------------------------
class TestWeatherEventEcosystem(ClimateAware, UsersAware):
    def test_get_multiple(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/weather_event")
        assert response.status_code == 200

        data = json.loads(response.text)[0]
        assert data["uid"] == g_data.ecosystem_uid
        event_1 = data["weather_events"][0]
        assert event_1["parameter"] == g_data.weather["parameter"]
        assert event_1["pattern"] == g_data.weather["pattern"]
        assert event_1["duration"] == g_data.weather["duration"]
        assert event_1["level"] == g_data.weather["level"]
        assert event_1["linked_actuator"] == g_data.weather["linked_actuator"]

    def test_get(self, client: TestClient):
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["uid"] == g_data.ecosystem_uid
        event_1 = data["weather_events"][0]
        assert event_1["parameter"] == g_data.weather["parameter"]
        assert event_1["pattern"] == g_data.weather["pattern"]
        assert event_1["duration"] == g_data.weather["duration"]
        assert event_1["level"] == g_data.weather["level"]
        assert event_1["linked_actuator"] == g_data.weather["linked_actuator"]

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
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.create
        assert dispatched["data"]["target"] == "weather_event"
        assert dispatched["data"]["kwargs"]["parameter"] == payload["parameter"]
        assert dispatched["data"]["kwargs"]["pattern"] == payload["pattern"]
        assert dispatched["data"]["kwargs"]["duration"] == payload["duration"]
        assert dispatched["data"]["kwargs"]["level"] == payload["level"]
        assert dispatched["data"]["kwargs"]["linked_actuator"] == payload["linked_actuator"]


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
        assert data["linked_actuator"] == g_data.weather["linked_actuator"]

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

        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/weather_event/u/{parameter}",
            json=payload,
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "crud"
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.update
        assert dispatched["data"]["target"] == "weather_event"
        assert dispatched["data"]["kwargs"]["parameter"] == parameter
        assert dispatched["data"]["kwargs"]["pattern"] == payload["pattern"]
        assert dispatched["data"]["kwargs"]["duration"] == payload["duration"]
        assert dispatched["data"]["kwargs"]["level"] == payload["level"]
        assert dispatched["data"]["kwargs"]["linked_actuator"] == payload["linked_actuator"]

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
        assert dispatched["data"]["routing"]["engine_uid"] == g_data.engine_uid
        assert dispatched["data"]["routing"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["action"] == gv.CrudAction.delete
        assert dispatched["data"]["target"] == "weather_event"
        assert dispatched["data"]["kwargs"]["parameter"] == parameter


# ------------------------------------------------------------------------------
#   Ecosystem actuators state
# ------------------------------------------------------------------------------
class TestEcosystemActuator(ActuatorsAware, UsersAware):
    def _assert_actuator_state(self, actuators_state: list[dict]):
        assert len(actuators_state) == 1
        state = actuators_state[0]
        assert state["group"] == g_data.actuator_record.group
        assert state["active"] == g_data.actuator_record.active
        assert state["mode"] == g_data.actuator_record.mode.name
        assert state["status"] == g_data.actuator_record.status
        assert state["level"] == g_data.actuator_record.level

    def test_get_multiple_state(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/actuators_state")
        assert response.status_code == 200

        data = json.loads(response.text)[0]
        assert data["uid"] == g_data.ecosystem_uid
        assert data["name"] == g_data.ecosystem_name
        self._assert_actuator_state(data["actuators_state"])

    def test_get_unique_state(self, client: TestClient):
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/actuators_state")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["uid"] == g_data.ecosystem_uid
        assert data["name"] == g_data.ecosystem_name
        self._assert_actuator_state(data["actuators_state"])

    def test_get_unique_state_failure_wrong_ecosystem(self, client: TestClient):
        response = client.get("/api/gaia/ecosystem/u/wrong_uid/actuators_state")
        assert response.status_code == 404

    def test_get_records(self, client: TestClient):
        actuator = g_data.actuator_record.group
        response = client.get(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/actuator_records/u/{actuator}")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["uid"] == g_data.ecosystem_uid
        assert data["group"] == actuator
        inner_data = data["values"][0]
        assert datetime.fromisoformat(inner_data[0]) == g_data.actuator_record.timestamp
        assert inner_data[1] == g_data.actuator_record.active
        assert inner_data[2] == g_data.actuator_record.mode
        assert inner_data[3] == g_data.actuator_record.status
        assert inner_data[4] == g_data.actuator_record.level

    def test_turn_actuator_failure_not_operator(self, client_user: TestClient):
        response = client_user.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/turn_actuator/u/heater"
        )
        assert response.status_code == 403

    def test_turn_actuator_failure_payload(self, client_operator: TestClient):
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/turn_actuator/u/heater",
        )
        assert response.status_code == 422

    def test_turn_actuator_success(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        actuator = g_data.actuator_record.group
        payload = {
            "mode": "automatic",
            "countdown": 0.0,
        }
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/turn_actuator/u/{actuator}",
            json=payload
        )
        assert response.status_code == 202

        dispatched = mock_dispatcher.emit_store[0]
        assert dispatched["event"] == "turn_actuator"
        assert dispatched["data"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert dispatched["data"]["actuator"] == gv.HardwareType.actuator
        assert dispatched["data"]["group"] == actuator
        assert dispatched["data"]["mode"] == payload["mode"]
        assert dispatched["data"]["countdown"] == payload["countdown"]

    def test_turn_actuator_failure_wrong_ecosystem(self, client_operator: TestClient):
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/wrong_uid/turn_actuator/u/{g_data.actuator_record.group}",
            json={"mode": "automatic", "countdown": 0.0},
        )
        assert response.status_code == 404

    def test_turn_actuator_failure_not_found(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/turn_actuator/u/not_a_group",
            json={"mode": "automatic", "countdown": 0.0},
        )
        assert response.status_code == 404
        # Nothing reached Gaia
        assert not mock_dispatcher.emit_store
