from datetime import datetime

from fastapi.testclient import TestClient
import pytest

from sqlalchemy_wrapper import AsyncSQLAlchemyWrapper

import gaia_validators as gv

from ouranos import json
from ouranos.core.database.models.gaia import CrudRequest

import tests.data.gaia as g_data
from tests.utils import MockAsyncDispatcher
from tests.class_fixtures import ActuatorsAware, UsersAware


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

    def test_turn_actuator_failure_wrong_countdown(
            self,
            client_operator: TestClient,
            mock_dispatcher: MockAsyncDispatcher,
    ):
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/turn_actuator/"
            f"u/{g_data.actuator_record.group}",
            json={"mode": "automatic", "countdown": 1e20},
        )
        assert response.status_code == 422
        # The instruction should be rejected before being sent
        assert not mock_dispatcher.emit_store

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

    @pytest.mark.asyncio
    async def test_turn_actuator_failure_broker_down(
            self,
            client_operator: TestClient,
            broker_down,
            db: AsyncSQLAlchemyWrapper,
    ):
        response = client_operator.put(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}/turn_actuator/"
            f"u/{g_data.actuator_record.group}",
            json={"mode": "automatic", "countdown": 0.0},
        )
        assert response.status_code == 503

        # Contrary to the crud requests, it must not be sent later
        async with db.scoped_session() as session:
            assert not await CrudRequest.get_pending(
                session, engine_uid=g_data.engine_uid)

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
