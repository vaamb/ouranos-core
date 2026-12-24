"""Link the climate parameters to their measure by name instead of by id

Revision ID: 8d41f7a2c95e
Revises: 57224d5af0c4
Create Date: 2026-12-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8d41f7a2c95e'
down_revision: Union[str, None] = '57224d5af0c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


def replace_linked_measure(
        old_column: str,
        new_column: sa.Column,
        referred_column: str,
) -> None:
    # The links are not converted: Gaia sends them again on its next connection
    foreign_keys = [
        foreign_key["name"]
        for foreign_key in sa.inspect(op.get_bind()).get_foreign_keys("environment_parameters")
        if foreign_key["name"] and old_column in foreign_key["constrained_columns"]
    ]
    with op.batch_alter_table("environment_parameters") as batch_op:
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        batch_op.drop_column(old_column)
        batch_op.add_column(new_column)
    # In its own batch: SQLite skips a constraint on a column added in the same batch
    with op.batch_alter_table("environment_parameters") as batch_op:
        batch_op.create_foreign_key(
            op.f(f"fk_environment_parameters_{new_column.name}_measures"),
            "measures", [new_column.name], [referred_column],
        )


def upgrade_ecosystems() -> None:
    replace_linked_measure(
        "linked_measure_id",
        sa.Column("linked_measure_name", sa.String(length=32), nullable=True),
        "name",
    )

def downgrade_ecosystems() -> None:
    replace_linked_measure(
        "linked_measure_name",
        sa.Column("linked_measure_id", sa.Integer(), nullable=True),
        "id",
    )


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
