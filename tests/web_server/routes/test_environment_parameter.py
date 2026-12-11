from fastapi.testclient import TestClient

import gaia_validators as gv

from ouranos import json

import tests.data.gaia as g_data
from tests.utils import MockAsyncDispatcher
from tests.class_fixtures import ClimateAware, UsersAware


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
               g_data.climate["linked_actuator_group_increase"]
        assert parameter_1["linked_actuator_group_decrease"] == \
               g_data.climate["linked_actuator_group_decrease"]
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

    def test_create_default_actuator_groups(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        # Gaia must receive the `<DEFAULT>` token, `None` would unlink the groups
        payload = g_data.climate.copy()
        payload["parameter"] = "humidity"
        del payload["linked_actuator_group_decrease"]
        del payload["linked_actuator_group_increase"]

        response = client_operator.post(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/environment_parameter/u",
            json=payload,
        )
        assert response.status_code == 202

        kwargs = mock_dispatcher.emit_store[0]["data"]["kwargs"]
        assert kwargs["linked_actuator_group_decrease"] == gv.DEFAULT_TOKEN
        assert kwargs["linked_actuator_group_increase"] == gv.DEFAULT_TOKEN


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
