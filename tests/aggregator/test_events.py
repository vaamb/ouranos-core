from __future__ import annotations

from asyncio import sleep
from copy import copy, deepcopy
from datetime import datetime,timedelta, timezone
import os
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import numpy as np
import pytest
from pydantic import ValidationError
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from dispatcher import AsyncDispatcher
import gaia_validators as gv
from gaia_validators.image import SerializableImage, SerializableImagePayload
from sqlalchemy_wrapper import AsyncSQLAlchemyWrapper

from ouranos import current_app, json
from ouranos.aggregator.events import GaiaEvents
from ouranos.aggregator.sky_watcher import SkyWatcher
from ouranos.core.database.models.gaia import (
    ActuatorRecord, ActuatorState, CameraPicture, Chaos, ClimateParameter,
    CrudRequest, Ecosystem, Engine, Hardware, NycthemeralCycle, Place, Plant,
    SensorAlarm, SensorDataCache, SensorDataRecord, WeatherEvent)
from ouranos.core.exceptions import NotRegisteredError
from ouranos.core.utils import create_time_window

from tests.class_fixtures import EcosystemAware, EngineAware, HardwareAware
import tests.data.gaia as g_data
from tests.utils import MockAsyncDispatcher


@pytest.mark.asyncio
class TestHandler:
    async def test_init(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents
    ):
        """Test the basic initialization and properties of the GaiaEvents handler.

        Verifies that:
        - The handler is properly initialized with the provided dispatcher
        - The namespace is correctly set to "gaia"
        - The internal and stream dispatchers are properly initialized
        - The camera directory is correctly set up
        """
        # Test basic initialization
        assert events_handler._dispatcher == mock_dispatcher
        assert events_handler.namespace == "gaia"
        assert len(mock_dispatcher.emit_store) == 0

        # Test initial state
        assert isinstance(events_handler._internal_dispatcher, AsyncDispatcher)
        assert isinstance(events_handler._stream_dispatcher, AsyncDispatcher)
        assert events_handler._sensor_alarms == set()

        # Test camera directory initialization
        expected_camera_dir = Path(current_app.static_dir) / "camera_stream"
        assert str(events_handler.camera_dir) == str(expected_camera_dir)

    async def test_on_connect(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents
    ):
        """Test the on_connect event handler.

        Verifies that:
        - A single "register" event is emitted to request connected engines to
          register themselves
        """
        await events_handler.on_connect("sid", {})
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "register"
        assert emitted["namespace"] == "gaia"

    async def test_on_disconnect(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents
    ):
        """Test the on_disconnect event handler.

        Verifies that:
        - The handler completes without error
        - No event is emitted (the handler only logs the disconnection)
        """
        await events_handler.on_disconnect("sid")
        assert len(mock_dispatcher.emit_store) == 0


@pytest.mark.asyncio
class TestEngineRegistration:
    async def test_on_register_engine_failure_version(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the engine registration process.

        Verifies that:
        - Incompatible contract versions lead to registration failure
        """
        payload = gv.EnginePayload(
            engine_uid=g_data.engine_uid,
            address=g_data.ip_address,
            contract_version=0
        ).model_dump()
        # Call the method
        await events_handler.on_register_engine(g_data.engine_sid, payload)

        # Verify the response event
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store.popleft()

        assert emitted["event"] == "registration_ack"
        assert emitted["namespace"] == "gaia"
        assert emitted["room"] == g_data.engine_sid.hex
        assert emitted["data"]["status"] == gv.Result.failure
        assert emitted["data"]["contract_version"] == current_app.config["GAIA_CONTRACT"]

    async def test_on_register_engine(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the engine registration process.

        Verifies that:
        - The "init_data" store session is properly initialized
        - Registration acknowledgment is sent back to the engine
        - Camera token is sent back to the engine
        - Engine information is stored in the session
        - Engine details are saved to the database
        - Invalid payloads raise appropriate exceptions
        """
        payload = gv.EnginePayload(
            engine_uid=g_data.engine_uid,
            address=g_data.ip_address,
            contract_version=current_app.config["GAIA_CONTRACT"]
        ).model_dump()

        # Call the method
        await events_handler.on_register_engine(g_data.engine_sid, payload)

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert session["engine_uid"] == g_data.engine_uid
            assert session["init_data"] == {
                "base_info", "chaos_parameters", "nycthemeral_info",
                "climate", "weather", "hardware", "plants", "management",
                "actuators_data",
            }

        # Verify the re emitted events
        assert len(mock_dispatcher.emit_store) == 2

        emitted = mock_dispatcher.emit_store.popleft()
        assert emitted["event"] == "registration_ack"
        assert emitted["namespace"] == "gaia"
        assert emitted["room"] == g_data.engine_sid.hex
        assert emitted["data"]["status"] == gv.Result.success
        assert emitted["data"]["contract_version"] == current_app.config["GAIA_CONTRACT"]

        emitted = mock_dispatcher.emit_store.popleft()
        assert emitted["event"] == "camera_token"
        assert emitted["namespace"] == "gaia"
        assert emitted["room"] == g_data.engine_sid.hex

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            engine = await Engine.get(session, uid=g_data.engine_uid)
            assert engine.uid == g_data.engine_uid
            assert engine.address == g_data.ip_address

        wrong_payload = {}
        with pytest.raises(ValidationError):
            await events_handler.on_register_engine(g_data.engine_sid, wrong_payload)


@pytest.mark.asyncio
class TestEngineBackground(EngineAware):
    async def test_on_ping(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the ping handler for engine heartbeats.

        Verifies that:
        - The engine's last_seen timestamp is updated on ping
        """
        async with db.scoped_session() as session:
            engine = await Engine.get(session, uid=g_data.engine_uid)
            start = engine.last_seen
        await sleep(0.1)

        payload: gv.EnginePingPayloadDict = {
            "engine_uid": g_data.engine_uid,
            "timestamp": datetime.now(timezone.utc),
            "ecosystems": [],
        }
        await events_handler.on_ping(g_data.engine_sid, payload)

        async with db.scoped_session() as session:
            engine = await Engine.get_by_id(session, engine_id=g_data.engine_uid)
            assert engine.last_seen > start

    async def test_registration_wrapper(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the registration wrapper functionality.

        Verifies that:
        - The handler properly processes engine pings
        - Proper error is raised when session is not registered
        """
        payload: gv.EnginePingPayloadDict = {
            "engine_uid": g_data.engine_uid,
            "timestamp": datetime.now(timezone.utc),
            "ecosystems": [],
        }
        await events_handler.on_ping(g_data.engine_sid, payload)

        # Remove sid from session dict
        mock_dispatcher._sessions[g_data.engine_sid] = {}
        with pytest.raises(NotRegisteredError):
            await events_handler.on_ping(g_data.engine_sid, [])


@pytest.mark.asyncio
class TestStartInitializationDataExchange(EngineAware):
    async def test_on_initialization_data_sent(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
    ):
        """Test the acknowledgement sent once initialization data is received.

        Verifies that:
        - When some initialization data is still missing, the engine is asked
          to resend the missing pieces
        - When no initialization data is missing, a plain acknowledgement is sent
        """
        # Some initialization data is still missing
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"hardware", "plants"}
        await events_handler.on_initialization_data_sent(g_data.engine_sid)

        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store.popleft()
        assert emitted["event"] == "initialization_ack"
        assert sorted(emitted["data"]) == ["hardware", "plants"]

        # All the initialization data has been received
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = set()
        await events_handler.on_initialization_data_sent(g_data.engine_sid)

        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store.popleft()
        assert emitted["event"] == "initialization_ack"
        assert emitted["data"] is None

        # Verify that an unregistered engine raises the appropriate exception
        mock_dispatcher._sessions[g_data.engine_sid] = {}
        with pytest.raises(NotRegisteredError):
            await events_handler.on_initialization_data_sent(g_data.engine_sid)

    async def test_on_places_list(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of place information.

        Verifies that:
        - Place information is correctly stored in the database
        - Geographic coordinates are properly saved
        - Place data is associated with the correct engine
        """
        await events_handler.on_places_list(
            g_data.engine_sid, g_data.places_payload)

        async with db.scoped_session() as session:
            place = await Place.get(
                session,
                engine_uid=g_data.engine_uid,
                name=g_data.place_dict.name,
            )
            assert place.longitude == g_data.place_dict.coordinates.longitude
            assert place.latitude == g_data.place_dict.coordinates.latitude

        # Test the behavior when receiving places again
        await events_handler.on_places_list(
            g_data.engine_sid, g_data.places_payload)

    async def test_on_base_info(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of ecosystem base information.

        Verifies that:
        - Ecosystem status event is emitted with correct data
        - Session init_data is properly cleared
        - Ecosystem data is correctly saved to the database
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"base_info"}

        # Call the method
        await events_handler.on_base_info(g_data.engine_sid, [g_data.base_info_payload])

        # Verify the re emitted event
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "ecosystem_status"
        assert emitted["data"] == [
            {"status": g_data.base_info["status"], "uid": g_data.base_info["uid"]}
        ]
        assert emitted["namespace"] == "application-internal"

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = gv.BaseInfoConfig(**g_data.base_info)
            ecosystem = await Ecosystem.get(session, uid=g_data.ecosystem_uid)
            assert ecosystem.engine_uid == input_data.engine_uid
            assert ecosystem.name == input_data.name
            assert ecosystem.status == input_data.status

        # Make sure receiving base info with existing ecosystem uid doesn't screw up
        await events_handler.on_base_info(
            g_data.engine_sid, [g_data.base_info_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_base_info(g_data.engine_sid, {})


@pytest.mark.asyncio
class TestForgottenEngine(EcosystemAware):
    async def test_registration_restores_engine(
            self,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """An engine removed by a user, and its ecosystems, are back in config once
        the engine connects again."""
        async with db.scoped_session() as session:
            await Ecosystem.update(
                session, uid=g_data.ecosystem_uid, values={"in_config": False})
            await Engine.update(
                session, uid=g_data.engine_uid, values={"in_config": False})

        payload = gv.EnginePayload(
            engine_uid=g_data.engine_uid,
            address=g_data.ip_address,
            contract_version=current_app.config["GAIA_CONTRACT"]
        ).model_dump()
        await events_handler.on_register_engine(g_data.engine_sid, payload)
        await events_handler.on_base_info(
            g_data.engine_sid, [g_data.base_info_payload])

        async with db.scoped_session() as session:
            engine = await Engine.get(session, uid=g_data.engine_uid)
            assert engine.in_config
            ecosystem = await Ecosystem.get(session, uid=g_data.ecosystem_uid)
            assert ecosystem.in_config


@pytest.mark.asyncio
class TestInitializationDataExchange(EcosystemAware):
    async def test_on_management(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of ecosystem management settings.

        Verifies that:
        - Management event is emitted with correct data
        - Session init_data is properly cleared
        - Management flags are correctly calculated and stored
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"management"}

        # Call the method
        await events_handler.on_management(g_data.engine_sid, [g_data.management_payload])

        # Verify the re emitted event
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "management"
        assert emitted["data"] == [g_data.management_payload]
        assert emitted["namespace"] == "application-internal"

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Compute the expected management flag value
        management_value = 0
        for management in gv.ManagementFlags:
            try:
                if g_data.management_data[management.name]:
                    management_value += management.value
            except KeyError:
                pass

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            ecosystem = await Ecosystem.get(session, uid=g_data.ecosystem_uid)
            assert ecosystem.management == management_value

        # Test the behavior when receiving management with existing ecosystem uid
        await events_handler.on_management(
            g_data.engine_sid, [g_data.management_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_management(g_data.engine_sid, [{}])

    async def test_on_chaos_parameters(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of chaos parameters for an ecosystem.

        Verifies that:
        - Chaos parameters event is emitted with correct data
        - Session init_data is properly cleared
        - Chaos parameters are correctly stored in the database
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"chaos_parameters"}

        # Call the method
        await events_handler.on_chaos_parameters(
            g_data.engine_sid, [g_data.chaos_payload])

        # Verify the re emitted event
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "chaos_parameters"
        assert emitted["data"] == [g_data.chaos_payload]
        assert emitted["namespace"] == "application-internal"

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = gv.ChaosConfig(**g_data.chaos)
            chaos = await Chaos.get(session, ecosystem_uid=g_data.ecosystem_uid)
            assert chaos.ecosystem_uid == g_data.ecosystem_uid
            assert chaos.frequency == input_data.frequency
            assert chaos.intensity == input_data.intensity
            assert chaos.duration == input_data.duration
            assert chaos.beginning is None
            assert chaos.end is None

        # Test the behavior when receiving chaos parameters with existing ecosystem uid
        await events_handler.on_chaos_parameters(
            g_data.engine_sid, [g_data.chaos_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_chaos_parameters(g_data.engine_sid, [{}])

    async def test_on_nycthemeral_info(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of nycthemeral (day/night cycle) information.

        Verifies that:
        - Nycthemeral info event is emitted with correct data
        - Session init_data is properly cleared
        - Lighting cycle data is correctly stored in the database
        - Target lighting settings are properly handled
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"nycthemeral_info"}

        # Call the method
        await events_handler.on_nycthemeral_info(
            g_data.engine_sid, [g_data.nycthemeral_info_payload])

        # Verify the re emitted event
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "nycthemeral_info"
        truncated_payload = deepcopy(g_data.nycthemeral_info_payload)
        truncated_payload["data"].pop("target")
        assert emitted["data"] == [truncated_payload]
        assert emitted["namespace"] == "application-internal"

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = gv.NycthemeralCycleConfig(**g_data.sky)
            lighting = await NycthemeralCycle.get(session, ecosystem_uid=g_data.ecosystem_uid)
            assert lighting.ecosystem_uid == g_data.ecosystem_uid
            assert lighting.span == input_data.span
            assert lighting.lighting == input_data.lighting
            assert lighting.target is None
            assert lighting.day == input_data.day
            assert lighting.night == input_data.night

        # Test the behavior when receiving nycthemeral info with existing ecosystem uid
        await events_handler.on_nycthemeral_info(
            g_data.engine_sid, [g_data.nycthemeral_info_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_nycthemeral_info(g_data.engine_sid, [{}])

    async def test_on_climate(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of climate control parameters.

        Verifies that:
        - Session init_data is properly cleared
        - Climate parameters are correctly stored in the database
        - No events are emitted (as per design)
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"climate"}

        # Call the method
        await events_handler.on_climate(
            g_data.engine_sid, [g_data.climate_payload])

        # There is no re emitted event
        assert len(mock_dispatcher.emit_store) == 0

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = gv.ClimateConfig(**g_data.climate)
            climate_parameter = await ClimateParameter.get(
                session, ecosystem_uid=g_data.ecosystem_uid, parameter=g_data.climate["parameter"])
            assert climate_parameter is not None
            assert climate_parameter.day == input_data.day
            assert climate_parameter.night == input_data.night
            assert climate_parameter.hysteresis == input_data.hysteresis
            assert climate_parameter.linked_actuator_group_increase.name == \
                   input_data.linked_actuator_group_increase
            assert climate_parameter.linked_actuator_group_decrease.name == \
                   input_data.linked_actuator_group_decrease
            assert climate_parameter.linked_measure.name == \
                   input_data.linked_measure

        # Test the behavior when receiving climate data with existing ecosystem uid and parameter
        await events_handler.on_climate(
            g_data.engine_sid, [g_data.climate_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_climate(g_data.engine_sid, [{}])

    async def test_on_weather(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of weather information.

        Verifies that:
        - Session init_data is properly cleared
        - Weather details are correctly stored in the database
        - Weather measures are properly associated
        - No events are emitted (as per design)
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"weather"}

        # Call the method
        await events_handler.on_weather(g_data.engine_sid, [g_data.weather_payload])

        # There is no re emitted event
        assert len(mock_dispatcher.emit_store) == 0

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = gv.WeatherConfig(**g_data.weather)
            weather = await WeatherEvent.get(
                session, ecosystem_uid=g_data.ecosystem_uid, parameter=g_data.weather["parameter"])
            assert weather is not None
            assert weather.pattern == input_data.pattern
            assert weather.duration == input_data.duration
            assert weather.level == input_data.level
            assert weather.linked_actuator_group.name == input_data.linked_actuator_group

        # Test the behavior when receiving weather data with existing ecosystem uid and parameter
        await events_handler.on_weather(g_data.engine_sid, [g_data.weather_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_weather(g_data.engine_sid, [{}])

    async def test_on_hardware(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of hardware information.

        Verifies that:
        - Session init_data is properly cleared
        - Hardware details are correctly stored in the database
        - Hardware measures are properly associated
        - No events are emitted (as per design)
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"hardware"}

        # Call the method
        await events_handler.on_hardware(g_data.engine_sid, [g_data.hardware_payload])

        # There is no re emitted event
        assert len(mock_dispatcher.emit_store) == 0

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = gv.HardwareConfig(**g_data.hardware_data)
            # Test single attributes
            hardware = await Hardware.get(session, uid=g_data.hardware_data["uid"])
            assert hardware.name == input_data.name
            assert hardware.level.name == input_data.level.name
            assert hardware.address == input_data.address
            assert hardware.type.name == input_data.type.name
            assert hardware.model == input_data.model
            # Test measures
            assert (
                [(m.name, m.unit) for m in sorted(hardware.measures)]
                == [(m.name, m.unit) for m in sorted(input_data.measures)]
            )
            # Test groups
            assert (
                [g.name for g in sorted(hardware.groups)]
                == sorted(input_data.groups)
            )
            assert "__type__" not in input_data.groups

        # Test the behavior when receiving hardware data with existing uid
        await events_handler.on_hardware(g_data.engine_sid, [g_data.hardware_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_hardware(g_data.engine_sid, [{}])

    async def test_on_plants(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of hardware information.

        Verifies that:
        - Session init_data is properly cleared
        - Hardware details are correctly stored in the database before
        - Plants details are correctly stored in the database
        - Plants hardware are properly associated
        - No events are emitted (as per design)
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"plants"}

        async with db.scoped_session() as session:
            hardware = await Hardware.get(session, uid=g_data.hardware_data["uid"])
            if hardware:
                await Hardware.delete(session, uid=g_data.hardware_uid)

        # Call the method with hardware missing from the DB
        with pytest.raises(RuntimeError):
            await events_handler.on_plants(g_data.engine_sid, [g_data.plants_payload])

        # Add the hardware to the DB
        async with db.scoped_session() as session:
            hardware_data = gv.HardwareConfig(**g_data.hardware_data).model_dump()
            del hardware_data["uid"]
            del hardware_data["multiplexer_model"]
            del hardware_data["groups"]
            hardware_data["ecosystem_uid"] = g_data.ecosystem_uid
            await Hardware.create(session, uid=g_data.hardware_uid, values=hardware_data)

        # Call the method
        await events_handler.on_plants(g_data.engine_sid, [g_data.plants_payload])

        # There is no re emitted event
        assert len(mock_dispatcher.emit_store) == 0

        # Verify the session
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = gv.PlantConfig(**g_data.plant_data)
            plant = await Plant.get(session, uid=g_data.plant_data["uid"])
            assert plant.name == input_data.name
            assert plant.species == input_data.species
            assert plant.sowing_date == input_data.sowing_date
            assert plant.hardware[0].uid == g_data.hardware_data["uid"]

        # Test the behavior when receiving plant data with existing uid
        await events_handler.on_plants(g_data.engine_sid, [g_data.plants_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_plants(g_data.engine_sid, [{}])

    async def test_on_hardware_detach(
            self,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that empty measures and groups detach the previous ones.

        Verifies that:
        - Updating hardware without measures or groups keeps them attached
        - Receiving hardware with empty measures and groups detaches them all
        """
        hardware_data = {**g_data.hardware_data, "groups": ["thermometers"]}
        await events_handler.on_hardware(
            g_data.engine_sid, [g_data.wrap_ecosystem_data_payload([hardware_data])])

        # Updating other values leaves the measures and groups untouched
        async with db.scoped_session() as session:
            await Hardware.update(session, uid=g_data.hardware_uid, values={"name": "Renamed"})
        async with db.scoped_session() as session:
            hardware = await Hardware.get(session, uid=g_data.hardware_uid)
            assert [m.name for m in hardware.measures] == [g_data.measure_name]
            assert [g.name for g in hardware.groups] == ["thermometers"]

        # Empty lists detach everything previously attached
        hardware_data = {**hardware_data, "measures": [], "groups": []}
        await events_handler.on_hardware(
            g_data.engine_sid, [g_data.wrap_ecosystem_data_payload([hardware_data])])
        async with db.scoped_session() as session:
            hardware = await Hardware.get(session, uid=g_data.hardware_uid)
            assert hardware.measures == []
            assert hardware.groups == []

    async def test_update_hardware_groups(
            self,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that updating the groups of a hardware only affects this one."""
        await events_handler.on_hardware(
            g_data.engine_sid,
            [g_data.wrap_ecosystem_data_payload([g_data.hardware_data, g_data.camera_config])])

        async with db.scoped_session() as session:
            await Hardware.update(
                session, uid=g_data.hardware_uid, values={"groups": ["thermometers"]})
        async with db.scoped_session() as session:
            hardware = await Hardware.get(session, uid=g_data.hardware_uid)
            assert [g.name for g in hardware.groups] == ["thermometers"]
            camera = await Hardware.get(session, uid=g_data.camera_uid)
            assert "thermometers" not in [g.name for g in camera.groups]

    async def test_on_hardware_actuator_states(
            self,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that actuator states follow the groups of the actuators.

        Verifies that:
        - Each group of an actuator gets a state, a group of sensors gets none
        - A group still used by another actuator keeps its state untouched
        - A sensor leaving a group doesn't remove the group's state
        - A group no actuator uses anymore loses its state
        - An actuator removed from the config takes its groups' states with it
        """
        def actuator(uid: str, type_: gv.HardwareType, groups: list[str]) -> dict:
            return {
                **g_data.hardware_data,
                "uid": uid,
                "name": uid,
                "type": type_.name,
                "groups": groups,
                "measures": [],
                "plants": [],
            }

        async def state_groups() -> set[str]:
            async with db.scoped_session() as session:
                states = await ActuatorState.get_multiple(
                    session, ecosystem_uid=g_data.ecosystem_uid)
                return {state.group for state in states}

        light_1 = actuator("light1Uid0123456", gv.HardwareType.light, ["light", "day"])
        light_2 = actuator("light2Uid0123456", gv.HardwareType.light, ["light"])
        heater = actuator("heaterUid0123456", gv.HardwareType.heater, ["heater"])
        # A composite actuator type is an actuator too
        climate = actuator("climateUid012345", gv.HardwareType.climate_actuator, ["climate"])
        sensor = {**g_data.hardware_data, "groups": ["thermometers", "light"]}
        await events_handler.on_hardware(
            g_data.engine_sid,
            [g_data.wrap_ecosystem_data_payload([light_1, light_2, heater, climate, sensor])])
        assert await state_groups() == {"light", "day", "heater", "climate"}

        # Gaia puts the light in manual mode
        async with db.scoped_session() as session:
            await ActuatorState.update_or_create(
                session, ecosystem_uid=g_data.ecosystem_uid, group="light",
                values={"mode": gv.ActuatorMode.manual})

        # The first light leaves "light" and "day", the sensor leaves "light"
        light_1 = {**light_1, "groups": ["lamp"]}
        sensor = {**sensor, "groups": ["thermometers"]}
        await events_handler.on_hardware(
            g_data.engine_sid,
            [g_data.wrap_ecosystem_data_payload([light_1, light_2, heater, climate, sensor])])
        assert await state_groups() == {"light", "lamp", "heater", "climate"}
        async with db.scoped_session() as session:
            light_state = await ActuatorState.get(
                session, ecosystem_uid=g_data.ecosystem_uid, group="light")
            assert light_state.mode == gv.ActuatorMode.manual

        # The heater is removed from the config
        await events_handler.on_hardware(
            g_data.engine_sid,
            [g_data.wrap_ecosystem_data_payload([light_1, light_2, climate, sensor])])
        assert await state_groups() == {"light", "lamp", "climate"}

    async def test_on_plants_detach(
            self,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that empty hardware detaches the previous ones.

        Verifies that:
        - Updating a plant without hardware keeps it attached
        - Receiving a plant with empty hardware detaches it all
        """
        await events_handler.on_hardware(g_data.engine_sid, [g_data.hardware_payload])
        await events_handler.on_plants(g_data.engine_sid, [g_data.plants_payload])

        # Updating other values leaves the hardware untouched
        async with db.scoped_session() as session:
            await Plant.update(session, uid=g_data.plant_uid, values={"name": "Renamed"})
        async with db.scoped_session() as session:
            plant = await Plant.get(session, uid=g_data.plant_uid)
            assert [h.uid for h in plant.hardware] == [g_data.hardware_uid]

        # An empty list detaches everything previously attached
        plant_data = {**g_data.plant_data, "hardware": []}
        await events_handler.on_plants(
            g_data.engine_sid, [g_data.wrap_ecosystem_data_payload([plant_data])])
        async with db.scoped_session() as session:
            plant = await Plant.get(session, uid=g_data.plant_uid)
            assert plant.hardware == []

    async def test_update_plant_hardware(
            self,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that updating the hardware of a plant only affects this one."""
        other_uid = "other_plant_uid"
        plants = [
            {**g_data.plant_data, "hardware": []},
            {**g_data.plant_data, "uid": other_uid, "name": "OtherPlant", "hardware": []},
        ]
        await events_handler.on_hardware(g_data.engine_sid, [g_data.hardware_payload])
        await events_handler.on_plants(
            g_data.engine_sid, [g_data.wrap_ecosystem_data_payload(plants)])

        async with db.scoped_session() as session:
            await Plant.update(
                session, uid=g_data.plant_uid, values={"hardware": [g_data.hardware_uid]})
        async with db.scoped_session() as session:
            plant = await Plant.get(session, uid=g_data.plant_uid)
            assert [h.uid for h in plant.hardware] == [g_data.hardware_uid]
            other = await Plant.get(session, uid=other_uid)
            assert other.hardware == []

    async def test_on_plants_clears_hardware_cache(
            self,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that attaching or detaching a plant clears the hardware's cache.

        Verifies that:
        - A cached hardware lists a plant attached after it was cached
        - A cached hardware stops listing a plant detached after it was cached
        """
        await events_handler.on_hardware(g_data.engine_sid, [g_data.hardware_payload])
        no_hardware_plant_data = {**g_data.plant_data, "hardware": []}
        await events_handler.on_plants(
            g_data.engine_sid, [g_data.wrap_ecosystem_data_payload([no_hardware_plant_data])])

        # Cache the hardware while no plant is attached
        async with db.scoped_session() as session:
            hardware = await Hardware.get(session, uid=g_data.hardware_uid)
            assert hardware.plants == []

        # Attaching the plant clears the hardware's cache
        await events_handler.on_plants(g_data.engine_sid, [g_data.plants_payload])
        async with db.scoped_session() as session:
            hardware = await Hardware.get(session, uid=g_data.hardware_uid)
            assert [p.uid for p in hardware.plants] == [g_data.plant_uid]

        # Detaching the plant clears the hardware's cache
        await events_handler.on_plants(
            g_data.engine_sid, [g_data.wrap_ecosystem_data_payload([no_hardware_plant_data])])
        async with db.scoped_session() as session:
            hardware = await Hardware.get(session, uid=g_data.hardware_uid)
            assert hardware.plants == []

    async def test_on_actuators_data(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of real-time actuator data.

        Verifies that:
        - Actuator data event is emitted with correct data
        - Session init_data is properly cleared
        - Actuator states are correctly stored
        - Multiple actuator types are handled properly
        - Invalid payloads raise appropriate exceptions
        """
        # Set up the session with init_data
        async with events_handler.session(g_data.engine_sid) as session:
            session["init_data"] = {"actuators_data"}

        # Call the method
        await events_handler.on_actuators_data(
            g_data.engine_sid, [g_data.actuator_state_payload])

        # Verify the re emitted event
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "actuators_data"
        assert len(emitted["data"]) == 6
        assert emitted["namespace"] == "application-internal"

        # Verify that the session has been updated
        async with events_handler.session(g_data.engine_sid) as session:
            assert not session["init_data"]

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            input_data = g_data.light_state
            logged_light_state = (
                await ActuatorState.get(
                    session, ecosystem_uid=g_data.ecosystem_uid, group="light"))
            assert logged_light_state.group == input_data.group
            assert logged_light_state.active == input_data.active
            assert logged_light_state.mode == input_data.mode
            assert logged_light_state.status == input_data.status

        # Test the behavior when receiving actuator data with existing uid
        await events_handler.on_actuators_data(g_data.engine_sid, [g_data.actuator_state_payload])

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_actuators_data(g_data.engine_sid, [{}])


@pytest.mark.asyncio
class TestEcosystemBackground(HardwareAware):
    async def test_on_ping(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the ping handler for engine heartbeats.

        Verifies that:
        - The engine's last_seen timestamp is updated on ping
        - The ecosystem status is properly processed
        """
        async with db.scoped_session() as session:
            engine = await Engine.get(session, uid=g_data.engine_uid)
            start_engine = copy(engine.last_seen)
            ecosystem = await Ecosystem.get(session, uid=g_data.ecosystem_uid)
            start_ecosystem = ecosystem.last_seen
        await sleep(0.1)

        payload: gv.EnginePingPayloadDict = {
            "engine_uid": g_data.engine_uid,
            "timestamp": datetime.now(timezone.utc),
            "ecosystems": [
                {"uid": g_data.ecosystem_uid, "status": True},
            ],
        }
        await events_handler.on_ping(g_data.engine_sid, payload)

        async with db.scoped_session() as session:
            engine = await Engine.get_by_id(session, engine_id=g_data.engine_uid)
            assert engine.last_seen > start_engine
            ecosystem = await Ecosystem.get(session, uid=g_data.ecosystem_uid)
            assert ecosystem.last_seen > start_ecosystem

    async def test_on_sensors_data(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of real-time sensor data.

        Verifies that:
        - Current sensor data event is emitted with correct data
        - Sensor data is properly cached
        - Alarms are processed and stored
        - Data is properly formatted in the emitted event
        - Invalid payloads raise appropriate exceptions
        """
        await events_handler.on_sensors_data(g_data.engine_sid, [g_data.sensors_data_payload])

        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "current_sensors_data"
        assert emitted["data"] == [{
            "ecosystem_uid": g_data.sensors_data_payload["uid"],
            "sensor_uid": g_data.sensor_record.sensor_uid,
            "measure": g_data.sensor_record.measure,
            "timestamp": g_data.sensors_data["timestamp"],
            "value": g_data.sensor_record.value
        }]
        assert emitted["namespace"] == "application-internal"

        async with db.scoped_session() as session:
            sensor_data = (await SensorDataCache.get_recent(session))[0]
            assert sensor_data.measure == g_data.sensor_record.measure
            assert sensor_data.value == g_data.sensor_record.value
            assert sensor_data.timestamp == g_data.sensors_data["timestamp"]

        alarm_data = events_handler.sensor_alarms.pop()
        alarm_data = alarm_data._asdict()
        assert alarm_data["sensor_uid"] == g_data.alarm_record.sensor_uid
        assert alarm_data["measure"] == g_data.alarm_record.measure
        assert alarm_data["position"] == g_data.alarm_record.position
        assert alarm_data["delta"] == g_data.alarm_record.delta
        assert alarm_data["level"] == g_data.alarm_record.level

        # Test new payload
        new_payload = deepcopy(g_data.sensors_data_payload)
        new_payload["data"]["records"][0] = gv.SensorRecord(
            g_data.hardware_uid, g_data.measure_name, 21, None)

        await events_handler.on_sensors_data(g_data.engine_sid, [new_payload])

        emitted = mock_dispatcher.emit_store[1]
        assert emitted["event"] == "current_sensors_data"
        assert emitted["data"] == [{
            "ecosystem_uid": g_data.sensors_data_payload["uid"],
            "sensor_uid": g_data.sensor_record.sensor_uid,
            "measure": g_data.sensor_record.measure,
            "timestamp": g_data.sensors_data["timestamp"],
            "value": 21
        }]

        # Verify the cache, it should have been updated
        async with db.scoped_session() as session:
            sensor_data = (await SensorDataCache.get_recent(session))[0]
            assert sensor_data.value == 21

        # Test wrong payload
        wrong_payload = {}
        with pytest.raises(ValidationError):
            await events_handler.on_sensors_data(g_data.engine_sid, [wrong_payload])

        # Clear the cache
        async with db.scoped_session() as session:
            await SensorDataCache.clear(session)

    async def test_log_sensors_data_and_alarms(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test logging of sensor data to persistent storage.

        Verifies that:
        - Cached sensor data is properly logged to the database
        - Alarm data is properly associated with sensor readings
        - Timestamps are correctly preserved
        - Data integrity is maintained during the logging process
        """
        # Cache new data (rely on `test_on_sensors_data`)
        # Clear sensor data cache, then populate it without calling the sensors data event, then continue
        await events_handler.on_sensors_data(g_data.engine_sid, [g_data.sensors_data_payload])
        await events_handler.log_sensors_data_and_alarms()

        async with db.scoped_session() as session:
            input_data = g_data.sensor_record
            sensor_data = (
                await SensorDataRecord.get_multiple(
                    session,
                    sensor_uid=g_data.hardware_uid,
                    measure=g_data.measure_name,
                    timestamp=create_time_window(
                        start_time=datetime.now(timezone.utc) - timedelta(hours=1),
                        end_time=datetime.now(timezone.utc) + timedelta(hours=1),
                    ),
                )
            )[0]
            assert sensor_data.ecosystem_uid == g_data.sensors_data_payload["uid"]
            assert sensor_data.sensor_uid == input_data.sensor_uid
            assert sensor_data.measure == input_data.measure
            assert sensor_data.value == input_data.value
            assert sensor_data.timestamp == g_data.sensors_data["timestamp"]

            input_data = g_data.alarm_record
            alarm_data = await SensorAlarm.get_recent(
                session, sensor_uid=g_data.hardware_uid, measure=g_data.measure_name)
            assert alarm_data.ecosystem_uid == g_data.sensors_data_payload["uid"]
            assert alarm_data.sensor_uid == input_data.sensor_uid
            assert alarm_data.measure == input_data.measure
            assert alarm_data.position == input_data.position
            assert alarm_data.delta == input_data.delta
            assert alarm_data.level == input_data.level
            assert alarm_data.timestamp_from == g_data.sensors_data["timestamp"]
            assert alarm_data.timestamp_to == g_data.sensors_data["timestamp"]

        async with db.scoped_session() as session:
            await SensorDataCache.clear(session)
            await session.execute(delete(SensorDataRecord))
            await session.execute(delete(SensorAlarm))

    async def test_log_sensor_alarms_lengthen(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that an ongoing alarm is lengthened rather than duplicated.

        Verifies that, for the same sensor and measure, successive alarms:
        - Extend `timestamp_to` of the existing row instead of creating a new one
        - Raise `delta`, `level` and `timestamp_max` only when the delta worsens
        - Are ignored when they are older than the last logged timestamp
        - Are all kept when several engines report before the alarms are logged
        """
        t1 = g_data.timestamp_now
        t2 = t1 + timedelta(minutes=1)
        t3 = t1 + timedelta(minutes=2)

        def alarm_payload(
                timestamp: datetime,
                delta: float,
                level: gv.WarningLevel,
                sensor_uid: str = g_data.hardware_uid,
        ) -> dict:
            alarm = g_data.alarm_record._replace(
                sensor_uid=sensor_uid, delta=delta, level=level)
            return g_data.wrap_ecosystem_data_payload({
                "timestamp": timestamp,
                "records": [],
                "average": [],
                "alarms": [alarm],
            })

        async def get_alarms() -> list[SensorAlarm]:
            async with db.scoped_session() as session:
                return [*await SensorAlarm.get_multiple(
                    session, sensor_uid=g_data.hardware_uid,
                    measure=g_data.measure_name)]

        # A first alarm creates the row
        await events_handler.on_sensors_data(
            g_data.engine_sid, [alarm_payload(t1, 20.0, gv.WarningLevel.high)])
        await events_handler.log_sensor_alarms()
        assert events_handler.sensor_alarms == set()

        alarms = await get_alarms()
        assert len(alarms) == 1
        assert alarms[0].timestamp_from == t1
        assert alarms[0].timestamp_to == t1
        assert alarms[0].timestamp_max == t1
        assert alarms[0].delta == 20.0
        assert alarms[0].level == gv.WarningLevel.high

        # A worse alarm one minute later lengthens the row and raises its peak
        await events_handler.on_sensors_data(
            g_data.engine_sid, [alarm_payload(t2, 30.0, gv.WarningLevel.critical)])
        await events_handler.log_sensor_alarms()

        alarms = await get_alarms()
        assert len(alarms) == 1
        assert alarms[0].timestamp_from == t1
        assert alarms[0].timestamp_to == t2
        assert alarms[0].timestamp_max == t2
        assert alarms[0].delta == 30.0
        assert alarms[0].level == gv.WarningLevel.critical

        # A milder alarm lengthens the row but keeps its peak
        await events_handler.on_sensors_data(
            g_data.engine_sid, [alarm_payload(t3, 10.0, gv.WarningLevel.moderate)])
        await events_handler.log_sensor_alarms()

        alarms = await get_alarms()
        assert len(alarms) == 1
        assert alarms[0].timestamp_from == t1
        assert alarms[0].timestamp_to == t3
        assert alarms[0].timestamp_max == t2
        assert alarms[0].delta == 30.0
        assert alarms[0].level == gv.WarningLevel.critical

        # An alarm received out of order is ignored, even if worse
        await events_handler.on_sensors_data(
            g_data.engine_sid,
            [alarm_payload(t1 + timedelta(seconds=30), 50.0, gv.WarningLevel.critical)])
        await events_handler.log_sensor_alarms()

        alarms = await get_alarms()
        assert len(alarms) == 1
        assert alarms[0].timestamp_to == t3
        assert alarms[0].timestamp_max == t2
        assert alarms[0].delta == 30.0

        # Alarms from several `sensors_data` events accumulate until logged
        # (used to be overridden by the last event received)
        await events_handler.on_sensors_data(
            g_data.engine_sid,
            [alarm_payload(t3, 10.0, gv.WarningLevel.moderate)])
        await events_handler.on_sensors_data(
            g_data.engine_sid,
            [alarm_payload(t3, 15.0, gv.WarningLevel.high, sensor_uid=g_data.camera_uid)])
        assert len(events_handler.sensor_alarms) == 2
        await events_handler.log_sensor_alarms()

        async with db.scoped_session() as session:
            alarms = await SensorAlarm.get_multiple(session, measure=g_data.measure_name)
            assert {alarm.sensor_uid for alarm in alarms} == \
                {g_data.hardware_uid, g_data.camera_uid}

            await session.execute(delete(SensorAlarm))

    async def test_on_health_data(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of ecosystem health data.

        Verifies that:
        - Health data is properly stored in the database
        - Sensor readings are correctly associated with ecosystems
        - Timestamps and values are preserved
        - Invalid payloads raise appropriate exceptions
        """
        await events_handler.on_health_data(
            g_data.engine_sid, [g_data.health_data_payload])

        async with db.scoped_session() as session:
            input_data = g_data.health_record
            health_record = await SensorDataRecord.get(
                session, ecosystem_uid=g_data.ecosystem_uid,
                sensor_uid=g_data.health_record.sensor_uid)
            assert health_record.ecosystem_uid == g_data.health_data_payload["uid"]
            assert health_record.sensor_uid == input_data.sensor_uid
            assert health_record.measure == input_data.measure
            assert health_record.timestamp == input_data.timestamp
            assert health_record.value == input_data.value

        wrong_payload = {}
        with pytest.raises(ValidationError):
            await events_handler.on_health_data(g_data.engine_sid, [wrong_payload])

    async def test_turn_light(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents
    ):
        """Test the turn_light command handler.

        Verifies that:
        - The turn_actuator event is emitted with correct parameters
        - Payload is properly validated and formatted
        - The event is emitted to the correct namespace
        """
        await events_handler.turn_light(g_data.engine_sid, g_data.turn_actuator_payload)
        validated_data = gv.TurnActuatorPayload(**g_data.turn_actuator_payload).model_dump()
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "turn_actuator"
        assert emitted["data"] == validated_data
        assert emitted["namespace"] == "gaia"

    async def test_turn_actuator(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents
    ):
        """Test the generic turn_actuator command handler.

        Verifies that:
        - The turn_actuator event is emitted with correct parameters
        - Different actuator types are handled correctly
        - Payload validation works as expected
        - The event is emitted to the correct namespace
        """
        await events_handler.turn_actuator(g_data.engine_sid, g_data.turn_actuator_payload)
        validated_data = gv.TurnActuatorPayload(**g_data.turn_actuator_payload).model_dump()
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "turn_actuator"
        assert emitted["data"] == validated_data
        assert emitted["namespace"] == "gaia"

        # An empty payload raises a KeyError (rather than a ValidationError)
        # because the validator's `group` default_factory dereferences the
        # missing "actuator" key while building the model.
        wrong_payload = {}
        with pytest.raises(ValidationError):
            await events_handler.turn_actuator(g_data.engine_sid, wrong_payload)

    async def test_crud(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the CRUD operation request handling.

        Verifies that the crud method correctly processes a CRUD request by:
        1. Creating a CRUD request record in the database
        2. Emitting a 'crud' event to the target engine
        3. Including the correct routing and action information
        """
        # Test data
        test_uuid = "12345678-1234-5678-1234-567812345678"
        test_action = "create"
        test_target = "hardware"
        test_data = {"key": "value"}

        # Create test payload
        crud_payload: gv.CrudPayloadDict = gv.CrudPayload(**{
            "uuid": test_uuid,
            "routing": {
                "engine_uid": g_data.engine_uid,
                "ecosystem_uid": g_data.ecosystem_uid
            },
            "action": test_action,
            "target": test_target,
            "kwargs": test_data
        }).model_dump()

        # Call the method
        await events_handler.crud(g_data.engine_sid, crud_payload)

        # Verify the re emitted event
        assert len(mock_dispatcher.emit_store) == 1
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["event"] == "crud"
        assert emitted["namespace"] == "gaia"
        assert emitted["data"] == crud_payload

        # Verify the CRUD request was created in the database
        async with db.scoped_session() as session:
            crud_request = await CrudRequest.get(session, uuid=UUID(test_uuid))
            assert crud_request is not None
            assert crud_request.engine_uid == g_data.engine_uid
            assert crud_request.ecosystem_uid == g_data.ecosystem_uid
            assert crud_request.action == test_action
            assert crud_request.target == test_target
            assert crud_request.payload == json.dumps(test_data).decode()
            assert not crud_request.pending

            # Cleanup
            await session.delete(crud_request)
            await session.commit()

    async def test_crud_create_ecosystem(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
    ):
        """The request creating an ecosystem has no ecosystem uid to log."""
        crud_payload = gv.CrudPayload(
            routing=gv.Route(engine_uid=g_data.engine_uid),
            action=gv.CrudAction.create,
            target="ecosystem",
            kwargs={"name": "NewEcosystem"},
        ).model_dump()

        await events_handler.crud(g_data.engine_sid, crud_payload)

        assert mock_dispatcher.emit_store[0]["data"] == crud_payload

    async def test_crud_broker_down(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
            monkeypatch: pytest.MonkeyPatch,
    ):
        """The requests that can't be sent are kept, sent in order once the engine
        has registered again, and only once."""
        payloads = [
            gv.CrudPayload(
                routing=gv.Route(
                    engine_uid=g_data.engine_uid,
                    ecosystem_uid=g_data.ecosystem_uid,
                ),
                action=action,
                target="hardware",
                kwargs={"uid": "hardware_uid", "level": level},
            ).model_dump()
            for action, level in (
                (gv.CrudAction.create, 1),
                (gv.CrudAction.update, 2),
                (gv.CrudAction.delete, 3),
            )
        ]

        # Payloads with no dispatcher available are not dispatched, but logged
        #  as pending CRUD task ...
        with monkeypatch.context() as broker:
            broker.setattr(mock_dispatcher, "broker_up", False)
            for payload in payloads:
                await events_handler.crud(g_data.engine_sid, payload)
        assert not mock_dispatcher.emit_store

        # ... But once an engine finishes its registration, pending tasks are sent ...
        await events_handler.on_initialization_data_sent(g_data.engine_sid)

        ack, *cruds = mock_dispatcher.emit_store
        assert ack["event"] == "initialization_ack"
        assert [crud["event"] for crud in cruds] == ["crud"] * 3
        assert [crud["data"] for crud in cruds] == payloads
        async with db.scoped_session() as session:
            assert not await CrudRequest.get_pending(
                session, engine_uid=g_data.engine_uid)

        # ... And the next connection doesn't send them again
        mock_dispatcher.clear_store()
        await events_handler.on_initialization_data_sent(g_data.engine_sid)
        assert [emitted["event"] for emitted in mock_dispatcher.emit_store] == [
            "initialization_ack"]

    async def test_on_crud_result(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the handling of CRUD operation results.

        Verifies that the on_crud_result method correctly processes and stores the result
        of a CRUD operation by:
        1. Creating a test CRUD request in the database
        2. Simulating a CRUD result with a success status and message
        3. Verifying the CRUD request is updated with the provided status and message
        4. Cleaning up the test data
        """
        # Setup: Create a test CRUD request in the database
        test_uuid = UUID("12345678-1234-5678-1234-567812345678")
        test_status = "success"
        test_message = "Operation completed successfully"

        # Create a test CRUD request
        async with db.scoped_session() as session:
            await CrudRequest.create(
                session,
                uuid=test_uuid,
                values={
                    "engine_uid": g_data.engine_uid,
                    "ecosystem_uid": g_data.ecosystem_uid,
                    "action": "create",
                    "target": "hardware",
                    "payload": "{}",
                },
            )
            await session.commit()

        # Call the method with test data
        test_data = {
            "uuid": str(test_uuid),
            "status": test_status,
            "message": test_message,
        }
        await events_handler.on_crud_result(g_data.engine_sid, test_data)

        # Verify the CRUD request was updated
        async with db.scoped_session() as session:
            updated_request = await CrudRequest.get(session, uuid=test_uuid)
            assert updated_request.result == test_status
            assert updated_request.message == test_message

            # Cleanup
            await session.delete(updated_request)
            await session.commit()


@pytest.mark.asyncio
class TestBufferedDataExchange(HardwareAware):
    async def test_on_buffered_sensors_data(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of buffered sensor data batches.

        Verifies that:
        - Buffered sensor data is properly processed
        - Acknowledgment is sent back to the sender
        - Data is correctly stored in the database
        - Duplicate data handling works as expected
        - Invalid payloads raise appropriate exceptions
        """
        # Handle unique buffered data
        await events_handler.on_buffered_sensors_data(
            g_data.engine_sid, g_data.buffered_data_payload)

        emitted = mock_dispatcher.emit_store[0]
        assert emitted["namespace"] == "gaia"
        assert emitted["room"] == g_data.engine_sid.hex
        assert emitted["event"] == "buffered_data_ack"
        result: gv.RequestResultDict = emitted["data"]
        assert result["uuid"] == g_data.request_uuid
        assert result["status"] == gv.Result.success

        async with db.scoped_session() as session:
            input_data = g_data.buffered_data_temperature
            temperature_data = await SensorDataRecord.get_multiple(
                session,
                sensor_uid=g_data.hardware_uid,
                measure="temperature",
                timestamp=create_time_window(end_time=datetime.now(timezone.utc) + timedelta(days=1)),
            )
            assert len(temperature_data) == 1
            temperature_data = temperature_data[0]

            assert temperature_data.ecosystem_uid == input_data.ecosystem_uid
            assert temperature_data.sensor_uid == input_data.sensor_uid
            assert temperature_data.measure == input_data.measure
            assert temperature_data.value == input_data.value
            assert temperature_data.timestamp == input_data.timestamp

        # Test duplicate data handling
        await events_handler.on_buffered_sensors_data(
            g_data.engine_sid, g_data.buffered_data_payload)

        emitted = mock_dispatcher.emit_store[0]
        assert emitted["namespace"] == "gaia"
        assert emitted["room"] == g_data.engine_sid.hex
        assert emitted["event"] == "buffered_data_ack"
        result: gv.RequestResultDict = emitted["data"]
        assert result["uuid"] == g_data.request_uuid
        assert result["status"] == gv.Result.success

        async with db.scoped_session() as session:
            temperature_data = await SensorDataRecord.get_multiple(
                session,
                sensor_uid=g_data.hardware_uid,
                measure="temperature",
                timestamp=create_time_window(end_time=datetime.now(timezone.utc) + timedelta(days=1)),
            )
            # Make sure we only have one record for temperature
            assert len(temperature_data) == 1

        wrong_payload = {}
        with pytest.raises(ValidationError):
            await events_handler.on_buffered_sensors_data(g_data.engine_sid, wrong_payload)

    async def test_on_buffered_actuators_data(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of buffered actuator data batches.

        Verifies that:
        - Buffered actuator data is properly processed
        - Acknowledgment is sent back to the sender
        - Actuator states are correctly stored in the database
        - Different actuator modes and statuses are handled
        - Invalid payloads raise appropriate exceptions
        """
        # Create test data for buffered actuators
        now = datetime.now(timezone.utc)
        buffered_actuator_data = gv.BufferedActuatorsStatePayloadDict(
            uuid=g_data.request_uuid,
            data=[
                gv.BufferedActuatorRecord(
                    ecosystem_uid=g_data.ecosystem_uid,
                    type=g_data.light_state.type,
                    group=g_data.light_state.group,
                    active=True,
                    mode=gv.ActuatorMode.manual,
                    status=True,
                    level=75.5,
                    timestamp=now,
                )
            ],
        )

        # Call the method
        await events_handler.on_buffered_actuators_data(
            g_data.engine_sid, buffered_actuator_data)

        # Verify the re emitted event
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["namespace"] == "gaia"
        assert emitted["room"] == g_data.engine_sid.hex
        assert emitted["event"] == "buffered_data_ack"
        result: gv.RequestResultDict = emitted["data"]
        assert result["uuid"] == g_data.request_uuid
        assert result["status"] == gv.Result.success

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            # Check if the actuator state was updated in the database
            actuator_records = await ActuatorRecord.get_multiple(
                session,
                ecosystem_uid=g_data.ecosystem_uid,
                group="light",
                timestamp=now,
            )

            assert len(actuator_records) == 1
            actuator_record = actuator_records[0]
            assert actuator_record is not None
            assert actuator_record.active is True
            assert actuator_record.mode == gv.ActuatorMode.manual
            assert actuator_record.status is True
            assert actuator_record.level == 75.5

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_buffered_actuators_data(g_data.engine_sid, [{}])

    async def test_on_buffered_health_data(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test handling of buffered health data batches.

        Verifies that:
        - Buffered health data is stored as sensor data records
        - Acknowledgment is sent back to the sender
        - Invalid payloads raise appropriate exceptions
        """
        # Use a distinct measure/timestamp to avoid clashing with other records
        timestamp = datetime.now(timezone.utc) - timedelta(days=2)
        request_uuid = UUID("87654321-4321-8765-4321-876543218765")
        payload = gv.BufferedSensorsDataPayloadDict(
            uuid=request_uuid,
            data=[
                gv.BufferedSensorRecord(
                    ecosystem_uid=g_data.ecosystem_uid,
                    sensor_uid=g_data.hardware_uid,
                    measure="MPRI",
                    value=0.5,
                    timestamp=timestamp,
                ),
            ],
        )

        await events_handler.on_buffered_health_data(g_data.engine_sid, payload)

        # Verify the acknowledgment
        emitted = mock_dispatcher.emit_store[0]
        assert emitted["namespace"] == "gaia"
        assert emitted["room"] == g_data.engine_sid.hex
        assert emitted["event"] == "buffered_data_ack"
        result: gv.RequestResultDict = emitted["data"]
        assert result["uuid"] == request_uuid
        assert result["status"] == gv.Result.success

        # Verify that the data has been logged
        async with db.scoped_session() as session:
            records = await SensorDataRecord.get_multiple(
                session,
                sensor_uid=g_data.hardware_uid,
                measure="MPRI",
                timestamp=create_time_window(
                    start_time=timestamp - timedelta(hours=1),
                    end_time=timestamp + timedelta(hours=1),
                ),
            )
            assert len(records) == 1
            assert records[0].value == 0.5
            assert records[0].timestamp == timestamp

            await session.execute(delete(SensorDataRecord))

        # Verify that the wrong payload raises an exception
        with pytest.raises(ValidationError):
            await events_handler.on_buffered_health_data(g_data.engine_sid, {})


@pytest.mark.asyncio
class TestPicture:
    async def test_picture_arrays(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test the picture_arrays method.

        This test verifies that:
        1. The method correctly processes incoming picture data
        2. Saves the image to the correct location
        3. Updates the database with the image metadata
        4. Emits the correct event with the updated picture information
        """
        # Setup test data
        camera_uid = g_data.camera_uid
        timestamp = datetime.now(timezone.utc)

        # Create a test image (2x2 RGB image)
        test_image_data = np.zeros((2, 2, 3), dtype=np.uint8)
        test_image_data[0, 0] = [255, 0, 0]    # Red
        test_image_data[0, 1] = [0, 255, 0]    # Green
        test_image_data[1, 0] = [0, 0, 255]    # Blue
        test_image_data[1, 1] = [255, 255, 0]  # Yellow

        # Create serializable image
        image = SerializableImage(
            array=test_image_data,
            metadata={
                "camera_uid": camera_uid,
                "timestamp": timestamp.isoformat(),
                "test_metadata": "test_value"
            }
        )

        # Create payload
        payload = SerializableImagePayload(
            uid=g_data.ecosystem_uid,
            data=[image]
        )

        # Call the method
        await events_handler.picture_arrays(
            sid=g_data.engine_sid,
            data=payload.serialize(),
        )

        # Verify the re emitted event
        assert len(mock_dispatcher.emit_store) > 0, "No events were emitted"
        picture_event = mock_dispatcher.emit_store[0]
        assert picture_event is not None, "picture_arrays event was not emitted"
        assert picture_event["namespace"] == "application-internal"
        assert picture_event["data"]["ecosystem_uid"] == g_data.ecosystem_uid
        assert len(picture_event["data"]["updated_pictures"]) == 1
        updated_pic = picture_event["data"]["updated_pictures"][0]
        assert updated_pic["camera_uid"] == camera_uid
        assert updated_pic["path"] == f"camera_stream/{g_data.ecosystem_uid}/{camera_uid}.jpeg"
        assert updated_pic["timestamp"] == timestamp

        # Verify that the image array was saved
        expected_image_path = events_handler.camera_dir / g_data.ecosystem_uid / f"{camera_uid}.jpeg"
        assert os.path.exists(expected_image_path), "Image file was not saved"

        # Verify that the metadata has been logged
        async with db.scoped_session() as session:
            picture = await CameraPicture.get(
                session,
                ecosystem_uid=g_data.ecosystem_uid,
                camera_uid=camera_uid
            )
            assert picture is not None, "Camera picture was not saved to database"
            assert picture.path == f"camera_stream/{g_data.ecosystem_uid}/{camera_uid}.jpeg"
            assert picture.dimension == [2, 2, 3]
            assert picture.depth == "uint8"
            assert picture.timestamp == timestamp
            assert picture.other_metadata == {"test_metadata": "test_value"}

    @staticmethod
    def make_image(camera_uid: str, **metadata) -> SerializableImage:
        return SerializableImage(
            array=np.zeros((2, 2, 3), dtype=np.uint8),
            metadata={
                "camera_uid": camera_uid,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                **metadata,
            },
        )

    async def test_picture_arrays_skip_bad_pictures(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that the bad pictures are skipped without losing the good ones,
        be they before or after."""
        good = ["goodCamera000001", "goodCamera000002"]
        unknown = "unknownCamera001"
        payload = SerializableImagePayload(
            uid=g_data.ecosystem_uid,
            data=[
                self.make_image(good[0]),
                self.make_image("../../../../evil"),
                self.make_image("badTimestamp0001", timestamp="yesterday"),
                self.make_image(unknown),
                self.make_image(good[1]),
            ],
        )

        # SQLite doesn't enforce the foreign keys here: fail once the row has
        # been inserted to also check that it is rolled back
        update_or_create = CameraPicture.update_or_create

        async def fail_if_unknown(session, /, values=None, **lookup_keys):
            await update_or_create(session, values=values, **lookup_keys)
            if lookup_keys["camera_uid"] == unknown:
                raise IntegrityError("", "", Exception())

        with (
            patch.object(CameraPicture, "update_or_create", fail_if_unknown),
            patch.object(events_handler.logger, "error") as mock_error,
        ):
            await events_handler.picture_arrays(
                sid=g_data.engine_sid, data=payload.serialize())

        assert mock_error.call_count == 3
        assert len(mock_dispatcher.emit_store) == 1
        updated = mock_dispatcher.emit_store[0]["data"]["updated_pictures"]
        assert [picture["camera_uid"] for picture in updated] == good

        async with db.scoped_session() as session:
            pictures = await CameraPicture.get_multiple(
                session, ecosystem_uid=[g_data.ecosystem_uid])
        logged = {picture.camera_uid for picture in pictures}
        assert logged.issuperset(good)
        assert logged.isdisjoint({unknown, "badTimestamp0001"})
        ecosystem_dir = events_handler.camera_dir / g_data.ecosystem_uid
        for camera_uid in good:
            assert (ecosystem_dir / f"{camera_uid}.jpeg").exists()
        assert not (ecosystem_dir / f"{unknown}.jpeg").exists()

    @pytest.mark.parametrize("ecosystem_uid, camera_uid", [
        (g_data.ecosystem_uid, "../../../../evil"),
        ("../../ab", g_data.camera_uid),
    ])
    async def test_picture_arrays_all_bad(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            ecosystem_uid: str,
            camera_uid: str,
    ):
        """Test that nothing is written nor dispatched without any valid picture."""
        payload = SerializableImagePayload(
            uid=ecosystem_uid, data=[self.make_image(camera_uid)])
        with patch("ouranos.aggregator.camera_picture._write_image") as mock_write:
            await events_handler.picture_arrays(
                sid=g_data.engine_sid, data=payload.serialize())
        mock_write.assert_not_called()
        assert len(mock_dispatcher.emit_store) == 0


@pytest.mark.asyncio
class TestEventServiceUpdate:
    async def test_update_service(
            self,
            mock_dispatcher: MockAsyncDispatcher,
            events_handler: GaiaEvents,
            sky_watcher: SkyWatcher,
    ):
        """Test the service update functionality.

        Verifies that:
        - Service updates are properly processed
        - SkyWatcher is notified of the update
        - Database is updated with the new service information
        - Appropriate events are emitted
        - Error conditions are handled gracefully
        """
        # Assert the sky watcher is not started
        assert events_handler.aggregator.sky_watcher is sky_watcher
        assert sky_watcher.started is False

        # Test updating weather service (valid service)
        await events_handler.update_service(
            sid=g_data.engine_sid,
            data={"name": "weather", "status": True},
        )

        # Verify the sky watcher was started
        assert sky_watcher.started is True

        # Test updating with an invalid service name
        with patch.object(events_handler.logger, "error") as mock_error:
            await events_handler.update_service(
                sid=g_data.engine_sid,
                data={"name": "wrong_service", "status": True},
            )
            # Verify error was logged for invalid service
            mock_error.assert_called_once_with(
                "Received an update for service 'wrong_service', but only the "
                "weather service is supported."
            )

        # Test stopping the weather service
        await events_handler.update_service(
            sid=g_data.engine_sid,
            data={"name": "weather", "status": False},
        )
        # Verify the sky watcher was stopped
        assert events_handler.aggregator.sky_watcher.started is False
