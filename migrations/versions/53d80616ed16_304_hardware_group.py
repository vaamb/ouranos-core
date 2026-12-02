"""Add HardwareGroup and link it with related tables

Revision ID: 53d80616ed16
Revises: 17c093dc188e
Create Date: 2025-11-03 13:47:06.432432

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "53d80616ed16"
down_revision: Union[str, None] = "17c093dc188e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


def upgrade_ecosystems() -> None:
    # `hardware_groups` is new in this release: when upgrading from the previous
    #  one, `fill-db` only creates it after the migrations, so the foreign keys
    #  can't reference it yet (PostgreSQL and MySQL/MariaDB refuse them)
    groups_exist = sa.inspect(op.get_bind()).has_table("hardware_groups")
    with op.batch_alter_table("environment_parameters") as batch_op:
        batch_op.add_column(sa.Column("linked_actuator_group_increase_id", sa.Integer(), nullable=True))
        if groups_exist:
            batch_op.create_foreign_key(
                "fk_environment_parameters_linked_actuator_group_increase",
                "hardware_groups", ["linked_actuator_group_increase_id"], ["id"])
        batch_op.add_column(sa.Column("linked_actuator_group_decrease_id", sa.Integer(), nullable=True))
        if groups_exist:
            batch_op.create_foreign_key(
                "fk_environment_parameters_linked_actuator_group_decrease",
                "hardware_groups", ["linked_actuator_group_decrease_id"], ["id"])
        batch_op.add_column(sa.Column("linked_measure_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_environment_parameters_linked_measure_id_measures",
            "measures", ["linked_measure_id"], ["id"])

def downgrade_ecosystems() -> None:
    linked_columns = {
        "linked_actuator_group_increase_id", "linked_actuator_group_decrease_id",
        "linked_measure_id",
    }
    # MySQL/MariaDB refuse to drop a column a foreign key uses. The names of
    #  the foreign keys depend on how the columns were created (this revision
    #  or `create_all()` naming convention), look them up
    foreign_keys = [
        foreign_key["name"]
        for foreign_key in sa.inspect(op.get_bind()).get_foreign_keys("environment_parameters")
        if foreign_key["name"]
        and linked_columns.intersection(foreign_key["constrained_columns"])
    ]
    with op.batch_alter_table("environment_parameters") as batch_op:
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        batch_op.drop_column("linked_actuator_group_increase_id")
        batch_op.drop_column("linked_actuator_group_decrease_id")
        batch_op.drop_column("linked_measure_id")
    op.drop_table("association_hardware_groups", if_exists=True)


def upgrade_app() -> None:
    pass

def downgrade_app() -> None:
    pass


def upgrade_system() -> None:
    pass

def downgrade_system() -> None:
    pass


def upgrade_archive() -> None:
    pass

def downgrade_archive() -> None:
    pass
