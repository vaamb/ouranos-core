"""More logical primary keys

Revision ID: 500b502bb663
Revises: a721d18f48c6
Create Date: 2024-08-06 23:33:57.399899

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '500b502bb663'
down_revision: Union[str, None] = 'a721d18f48c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


def _get_pk_name(table_name: str) -> str | None:
    # The primary key name depends on how the table was created. Before 0.8.0,
    #  the models had no naming convention: SQLite leaves it unnamed (batch
    #  mode then replaces it on creation) and PostgreSQL names it
    #  "<table>_pkey". Since then, it is "pk_<table>". MySQL/MariaDB always
    #  report "PRIMARY"
    return sa.inspect(op.get_bind()).get_pk_constraint(table_name)["name"]


def upgrade_ecosystems() -> None:
    pk_name = _get_pk_name("hardware")
    with op.batch_alter_table("hardware") as batch_op:
        if pk_name:
            batch_op.drop_constraint(pk_name, type_="primary")
        batch_op.create_primary_key("pk_hardware", ["uid"])

    with op.batch_alter_table("environment_parameters") as batch_op:
        # Dropping the primary key column drops the primary key with it
        batch_op.drop_column("id")
        batch_op.create_primary_key("pk_environment_parameters", ["ecosystem_uid", "parameter"])

def downgrade_ecosystems() -> None:
    pk_name = _get_pk_name("hardware")
    with op.batch_alter_table("hardware") as batch_op:
        if pk_name:
            batch_op.drop_constraint(pk_name, type_="primary")
        batch_op.create_primary_key("pk_hardware", ["uid", "ecosystem_uid"])

    pk_name = _get_pk_name("environment_parameters")
    with op.batch_alter_table("environment_parameters") as batch_op:
        if pk_name:
            batch_op.drop_constraint(pk_name, type_="primary")
        batch_op.add_column(sa.Column("id", sa.INTEGER(), nullable=False, primary_key=True))

    # First revision of 0.8.0: drop the tables `fill-db` created for it
    op.drop_table("camera_pictures_info", if_exists=True)


def upgrade_app() -> None:
    pass

def downgrade_app() -> None:
    # First revision of 0.8.0: drop the tables `fill-db` created for it,
    #  children first
    for table_name in (
            "wiki_articles_modifications", "wiki_articles_pictures",
            "wiki_articles", "wiki_topics",
    ):
        op.drop_table(table_name, if_exists=True)


def upgrade_system() -> None:
    pass

def downgrade_system() -> None:
    pass


def upgrade_archive() -> None:
    pass

def downgrade_archive() -> None:
    pass
