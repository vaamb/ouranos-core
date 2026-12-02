"""Remove unused "pk_pattern" constraint in "weather_events"

Revision ID: a5c9f317bcea
Revises: 226f20fc21cd
Create Date: 2026-04-05 10:11:32.753177

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import sqlite


# revision identifiers, used by Alembic.
revision: str = 'a5c9f317bcea'
down_revision: Union[str, None] = '226f20fc21cd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


def _replace_weather_events_pk(columns: list[str]) -> None:
    inspector = sa.inspect(op.get_bind())
    # The table was added and fixed in the same release cycle: databases
    #  upgraded from an older release don't have it yet, `fill-db` will create
    #  it with the right primary key
    if not inspector.has_table("weather_events"):
        return
    pk = inspector.get_pk_constraint("weather_events")
    if pk["constrained_columns"] == columns:
        return
    with op.batch_alter_table("weather_events") as batch_op:
        # The name depends on how the primary key was created ("pk_weather_events"
        #  by `create_all()`, "PRIMARY" on MySQL/MariaDB), look it up. An unnamed
        #  one is only possible on SQLite, where batch mode replaces it anyway
        if pk["name"]:
            batch_op.drop_constraint(pk["name"], type_="primary")
        batch_op.create_primary_key("pk_weather_events", columns)


def upgrade_ecosystems() -> None:
    _replace_weather_events_pk(["ecosystem_uid", "parameter"])

def downgrade_ecosystems() -> None:
    _replace_weather_events_pk(["ecosystem_uid", "parameter", "pattern"])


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
