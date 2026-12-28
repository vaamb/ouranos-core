"""Mark the CRUD requests still to be sent to Gaia, and allow to log the ones
creating an ecosystem, which have no ecosystem uid

Revision ID: e2c84b6f1a07
Revises: 9d3f5b7c20e8
Create Date: 2026-12-28 23:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e2c84b6f1a07'
down_revision: Union[str, None] = '9d3f5b7c20e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


def upgrade_ecosystems() -> None:
    with op.batch_alter_table("crud_requests") as batch_op:
        batch_op.add_column(
            sa.Column(
                "pending", sa.Boolean(), nullable=False,
                server_default=sa.sql.false(),
            )
        )
        batch_op.alter_column(
            "ecosystem_uid", existing_type=sa.String(length=8), nullable=True)

def downgrade_ecosystems() -> None:
    crud_requests = sa.table("crud_requests", sa.column("ecosystem_uid"))
    op.execute(crud_requests.delete().where(crud_requests.c.ecosystem_uid.is_(None)))
    with op.batch_alter_table("crud_requests") as batch_op:
        batch_op.alter_column(
            "ecosystem_uid", existing_type=sa.String(length=8), nullable=False)
        batch_op.drop_column("pending")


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
