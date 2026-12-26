import pytest

from sqlalchemy_wrapper import AsyncSQLAlchemyWrapper

from ouranos.core.database.models.gaia import ClimateParameter

from tests.class_fixtures import EcosystemAware
import tests.data.gaia as g_data


@pytest.mark.asyncio
class TestClimateParameter(EcosystemAware):
    async def test_update_linked_actuators(
            self,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that `ClimateParameter.update()` links the actuator groups
        of the parameter's ecosystem."""
        climate_config = g_data.climate.copy()
        lookup_keys = {
            "ecosystem_uid": g_data.ecosystem_uid,
            "parameter": climate_config.pop("parameter"),
        }
        async with db.scoped_session() as session:
            await ClimateParameter.create(
                session, values=climate_config, _on_conflict_do="update",
                **lookup_keys)
            await ClimateParameter.update(
                session,
                values={
                    "linked_actuator_group_decrease": None,
                    "linked_actuator_group_increase": "heat_mat",
                },
                **lookup_keys,
            )

        async with db.scoped_session() as session:
            climate_parameter = await ClimateParameter.get(session, **lookup_keys)
            assert climate_parameter is not None
            increase = climate_parameter.linked_actuator_group_increase
            assert increase is not None
            assert increase.ecosystem_uid == g_data.ecosystem_uid
            assert increase.name == "heat_mat"
            assert climate_parameter.linked_actuator_group_decrease is None

    async def test_update_one_linked_actuator(
            self,
            db: AsyncSQLAlchemyWrapper,
    ):
        """Test that `ClimateParameter.update()` only touches the actuator
        group directions present in the values."""
        climate_config = g_data.climate.copy()
        lookup_keys = {
            "ecosystem_uid": g_data.ecosystem_uid,
            "parameter": climate_config.pop("parameter"),
        }
        async with db.scoped_session() as session:
            await ClimateParameter.create(
                session, values=climate_config, _on_conflict_do="update",
                **lookup_keys)
            await ClimateParameter.update(
                session,
                values={"linked_actuator_group_increase": "heat_mat"},
                **lookup_keys,
            )

        async with db.scoped_session() as session:
            climate_parameter = await ClimateParameter.get(session, **lookup_keys)
            assert climate_parameter is not None
            assert climate_parameter.linked_actuator_group_increase_name == "heat_mat"
            # Absent from the update: kept as created
            assert climate_parameter.linked_actuator_group_decrease_name == \
                   g_data.climate["linked_actuator_group_decrease"]
