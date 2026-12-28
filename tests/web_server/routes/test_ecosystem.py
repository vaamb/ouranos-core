from datetime import datetime, time

from fastapi.testclient import TestClient
import pytest

import gaia_validators as gv

from ouranos import json
from ouranos.core.database.models.gaia import CrudRequest, Ecosystem, Engine

import tests.data.gaia as g_data
from tests.utils import MockAsyncDispatcher
from tests.class_fixtures import EcosystemAware, ClimateAware, UsersAware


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

    @pytest.mark.asyncio
    async def test_create_failure_broker_down(
            self,
            client_operator: TestClient,
            broker_down,
            db,
    ):
        payload = {
            "name": "NewEcosystem",
            "engine_uid": g_data.engine_uid,
        }
        response = client_operator.post("/api/gaia/ecosystem/u", json=payload)
        assert response.status_code == 503

        # The request is saved for the aggregator to send it later
        async with db.scoped_session() as session:
            request, = await CrudRequest.get_pending(
                session, engine_uid=g_data.engine_uid)
            assert request.ecosystem_uid is None
            assert request.action == gv.CrudAction.create
            assert request.target == "ecosystem"
            assert json.loads(request.payload)["name"] == payload["name"]
            await CrudRequest.delete(session, uuid=request.uuid)

    @pytest.mark.asyncio
    async def test_delete_failure_broker_down(
            self,
            client_operator: TestClient,
            broker_down,
            db,
    ):
        response = client_operator.delete(
            f"/api/gaia/ecosystem/u/{g_data.ecosystem_uid}")
        assert response.status_code == 503

        async with db.scoped_session() as session:
            request, = await CrudRequest.get_pending(
                session, engine_uid=g_data.engine_uid)
            assert request.ecosystem_uid == g_data.ecosystem_uid
            assert request.action == gv.CrudAction.delete

        # The clients can tell it hasn't been sent yet
        response = client_operator.get(
            f"/api/gaia/engine/u/{g_data.engine_uid}/crud_requests")
        data, = json.loads(response.text)
        assert data["pending"] is True
        assert data["completed"] is False

        async with db.scoped_session() as session:
            await CrudRequest.delete(session, uuid=request.uuid)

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
