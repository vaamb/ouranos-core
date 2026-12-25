"""Rework the unique constraints and indexes of the sensor, actuator and system
records, so the index of each unique constraint also backs the time-window
queries, and drop the indexes this makes redundant

Revision ID: 5d49ca4c0120
Revises: 8d41f7a2c95e
Create Date: 2026-12-01 21:25:32.214547

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5d49ca4c0120'
down_revision: Union[str, None] = '8d41f7a2c95e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


former_sensor_records_columns = ["timestamp", "ecosystem_uid", "sensor_uid", "measure"]
sensor_records_columns = ["sensor_uid", "timestamp", "measure"]
actuator_records_columns = ["ecosystem_uid", "group", "timestamp"]
system_records_columns = ["system_uid", "timestamp"]


def is_mysql() -> bool:
    return op.get_bind().dialect.name in ("mariadb", "mysql")


def get_unused_fk_columns() -> list[str]:
    # MySQL/MariaDB require an index on the foreign key columns. "sensor_uid" is
    #  covered by the unique constraint, the others need to keep theirs
    if is_mysql():
        return ["sensor_uid"]
    return ["ecosystem_uid", "measure", "sensor_uid"]


def delete_duplicates(table_name: str, columns: list[str]) -> None:
    # Keep the first record of each set of duplicates. The kept ids go through a
    #  derived table: MySQL/MariaDB can't select from the table it deletes from
    table = sa.table(table_name, *(sa.column(column) for column in ("id", *columns)))
    kept_ids = (
        sa.select(sa.func.min(table.c.id).label("id"))
        .group_by(*(table.c[column] for column in columns))
        .subquery("kept_ids")
    )
    op.execute(table.delete().where(table.c.id.not_in(sa.select(kept_ids.c.id))))


def restore_fk_index(table_name: str, name: str, columns: list[str]) -> None:
    # MySQL/MariaDB drop the index they created for a foreign key once another one
    #  covers it, and then refuse to drop the latter
    if not is_mysql():
        return
    inspector = sa.inspect(op.get_bind())
    if name not in {index["name"] for index in inspector.get_indexes(table_name)}:
        op.create_index(name, table_name, columns)


# In each batch, the new indexes are created before the former ones are dropped:
#  MySQL/MariaDB always need one for the foreign keys
def upgrade_ecosystems() -> None:
    with op.batch_alter_table("sensor_records") as batch_op:
        batch_op.create_unique_constraint(
            "uq_sensor_records_sensor_uid", sensor_records_columns)
        batch_op.create_index("ix_sensor_records_timestamp", ["timestamp"], unique=False)
        batch_op.drop_constraint("_no_repost_constraint", type_="unique")
        batch_op.drop_index("idx_sensor_records_sensor_uid_timestamp")
        for column in get_unused_fk_columns():
            batch_op.drop_index(f"ix_sensor_records_{column}")

    # Buffered records sent twice by Gaia were logged twice
    delete_duplicates("actuator_records", actuator_records_columns)
    with op.batch_alter_table("actuator_records") as batch_op:
        batch_op.create_unique_constraint(
            "uq_actuator_records_ecosystem_uid", actuator_records_columns)
        batch_op.create_index("ix_actuator_records_timestamp", ["timestamp"], unique=False)
        for column in ("ecosystem_uid", "group"):
            batch_op.drop_index(f"ix_actuator_records_{column}")

def downgrade_ecosystems() -> None:
    restore_fk_index(
        "actuator_records", "fk_actuator_records_hardware_groups", ["ecosystem_uid", "group"])
    with op.batch_alter_table("actuator_records") as batch_op:
        for column in ("ecosystem_uid", "group"):
            batch_op.create_index(f"ix_actuator_records_{column}", [column], unique=False)
        batch_op.drop_index("ix_actuator_records_timestamp")
        batch_op.drop_constraint("uq_actuator_records_ecosystem_uid", type_="unique")

    with op.batch_alter_table("sensor_records") as batch_op:
        for column in get_unused_fk_columns():
            batch_op.create_index(f"ix_sensor_records_{column}", [column], unique=False)
        batch_op.create_index(
            "idx_sensor_records_sensor_uid_timestamp", ["sensor_uid", "timestamp"], unique=False)
        batch_op.create_unique_constraint(
            "_no_repost_constraint", former_sensor_records_columns)
        batch_op.drop_index("ix_sensor_records_timestamp")
        batch_op.drop_constraint("uq_sensor_records_sensor_uid", type_="unique")


def upgrade_app() -> None:
    pass

def downgrade_app() -> None:
    pass


def upgrade_system() -> None:
    delete_duplicates("system_records", system_records_columns)
    with op.batch_alter_table("system_records") as batch_op:
        batch_op.create_unique_constraint(
            "uq_system_records_system_uid", system_records_columns)
        batch_op.create_index("ix_system_records_timestamp", ["timestamp"], unique=False)

def downgrade_system() -> None:
    restore_fk_index(
        "system_records", "fk_system_records_system_uid_systems", ["system_uid"])
    with op.batch_alter_table("system_records") as batch_op:
        batch_op.drop_index("ix_system_records_timestamp")
        batch_op.drop_constraint("uq_system_records_system_uid", type_="unique")


# The archives are only written to: they don't need the indexes nor the constraint
def upgrade_archive() -> None:
    with op.batch_alter_table("sensor_records_archive") as batch_op:
        batch_op.drop_constraint("_no_repost_constraint", type_="unique")
        for column in ("ecosystem_uid", "measure", "sensor_uid"):
            batch_op.drop_index(f"ix_sensor_records_archive_{column}")

    with op.batch_alter_table("actuator_records_archive") as batch_op:
        for column in ("ecosystem_uid", "group"):
            batch_op.drop_index(f"ix_actuator_records_archive_{column}")

def downgrade_archive() -> None:
    with op.batch_alter_table("actuator_records_archive") as batch_op:
        for column in ("ecosystem_uid", "group"):
            batch_op.create_index(f"ix_actuator_records_archive_{column}", [column], unique=False)

    with op.batch_alter_table("sensor_records_archive") as batch_op:
        for column in ("ecosystem_uid", "measure", "sensor_uid"):
            batch_op.create_index(f"ix_sensor_records_archive_{column}", [column], unique=False)
        batch_op.create_unique_constraint(
            "_no_repost_constraint", former_sensor_records_columns)
