"""Key actuator states and records by actuator group instead of hardware type

Revision ID: c16fbde120fa
Revises: fcd8a54453e0
Create Date: 2026-11-25 23:04:02.636016

"""
from typing import Sequence, Union

from alembic import op
from alembic.operations import BatchOperations
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c16fbde120fa'
down_revision: Union[str, None] = 'fcd8a54453e0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


# Frozen copy of the former `gv.HardwareType` column type
hardware_type_enum = sa.Enum(
    "sensor", "light", "heater", "cooler", "humidifier", "dehumidifier", "fan",
    "camera", "actuator", "temperature_actuator", "humidity_actuator",
    "climate_actuator", name="hardwaretype")
hardware_type_values = hardware_type_enum.enums


def actuators_type_to_group(batch_op: BatchOperations) -> None:
    # Change the type first and rename after, so `postgresql_using` refers to
    #  the column by its current name
    batch_op.alter_column(
        "type",
        existing_type=hardware_type_enum,
        type_=sa.String(length=32),
        existing_nullable=False,
        postgresql_using='"type"::text',
    )
    batch_op.alter_column(
        "type",
        new_column_name="group",
        existing_type=sa.String(length=32),
        existing_nullable=False,
    )


def actuators_group_to_type(batch_op: BatchOperations) -> None:
    batch_op.alter_column(
        "group",
        existing_type=sa.String(length=32),
        type_=hardware_type_enum,
        existing_nullable=False,
        postgresql_using='"group"::hardwaretype',
    )
    batch_op.alter_column(
        "group",
        new_column_name="type",
        existing_type=hardware_type_enum,
        existing_nullable=False,
    )


def upgrade_ecosystems() -> None:
    bind = op.get_bind()
    # The new `group` columns reference `hardware_groups.name`: the former
    #  types are the default group names, create the ones missing
    actuator_states = sa.table("actuator_states", sa.column("type"))
    actuator_records = sa.table("actuator_records", sa.column("type"))
    hardware_groups = sa.table("hardware_groups", sa.column("name"))
    used_types = set(
        bind.execute(
            sa.union(
                sa.select(actuator_states.c.type),
                sa.select(actuator_records.c.type),
            )
        )
        .scalars()
    )
    existing_groups = set(
        bind.execute(
            sa.select(hardware_groups.c.name)
        )
        .scalars()
    )
    missing_groups = used_types - existing_groups
    if missing_groups:
        op.bulk_insert(
            hardware_groups,
            [{"name": name} for name in sorted(missing_groups)],
        )

    with op.batch_alter_table("actuator_states") as batch_op:
        actuators_type_to_group(batch_op)
    # In its own batch: SQLite skips a constraint on a column renamed in the same batch
    with op.batch_alter_table("actuator_states") as batch_op:
        batch_op.create_foreign_key(
            "fk_actuator_states_group_hardware_groups",
            "hardware_groups", ["group"], ["name"],
        )

    with op.batch_alter_table("actuator_records") as batch_op:
        actuators_type_to_group(batch_op)
    # In its own batch: SQLite skips a constraint on a column renamed in the same batch
    with op.batch_alter_table("actuator_records") as batch_op:
        batch_op.create_foreign_key(
            "fk_actuator_records_group_hardware_groups",
            "hardware_groups", ["group"], ["name"],
        )
    # Outside the batch: SQLite can't index a column renamed in the same batch
    op.create_index("ix_actuator_records_group", "actuator_records", ["group"])

def downgrade_ecosystems() -> None:
    # Rows of a custom group have no hardware type to go back to
    for table_name in ("actuator_states", "actuator_records"):
        table = sa.table(table_name, sa.column("group"))
        op.execute(
            table.delete().where(table.c.group.not_in(hardware_type_values))
        )

    op.drop_index("ix_actuator_records_group", table_name="actuator_records")
    with op.batch_alter_table("actuator_records") as batch_op:
        batch_op.drop_constraint(
            "fk_actuator_records_group_hardware_groups", type_="foreignkey")
        actuators_group_to_type(batch_op)

    with op.batch_alter_table("actuator_states") as batch_op:
        batch_op.drop_constraint(
            "fk_actuator_states_group_hardware_groups", type_="foreignkey")
        actuators_group_to_type(batch_op)


def upgrade_app() -> None:
    pass

def downgrade_app() -> None:
    pass


def upgrade_system() -> None:
    pass

def downgrade_system() -> None:
    pass


def upgrade_archive() -> None:
    with op.batch_alter_table("actuator_records_archive") as batch_op:
        actuators_type_to_group(batch_op)
    # Outside the batch: SQLite can't index a column renamed in the same batch
    op.create_index(
        "ix_actuator_records_archive_group", "actuator_records_archive", ["group"])

def downgrade_archive() -> None:
    # Rows of a custom group have no hardware type to go back to
    table = sa.table("actuator_records_archive", sa.column("group"))
    op.execute(
        table.delete().where(table.c.group.not_in(hardware_type_values))
    )

    op.drop_index(
        "ix_actuator_records_archive_group", table_name="actuator_records_archive")
    with op.batch_alter_table("actuator_records_archive") as batch_op:
        actuators_group_to_type(batch_op)
