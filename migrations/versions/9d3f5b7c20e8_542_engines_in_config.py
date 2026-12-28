"""Add "in_config" to the engines, to hide the ones not in use anymore

Revision ID: 9d3f5b7c20e8
Revises: b3e7a1d94c52
Create Date: 2026-12-28 23:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9d3f5b7c20e8'
down_revision: Union[str, None] = 'b3e7a1d94c52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


def upgrade_ecosystems() -> None:
    with op.batch_alter_table("engines") as batch_op:
        batch_op.add_column(
            sa.Column(
                "in_config", sa.Boolean(), nullable=False,
                server_default=sa.sql.true(),
            )
        )

def downgrade_ecosystems() -> None:
    with op.batch_alter_table("engines") as batch_op:
        batch_op.drop_column("in_config")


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
