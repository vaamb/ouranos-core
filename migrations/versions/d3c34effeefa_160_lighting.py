"""Lightings to nycthemeral cycles

Revision ID: d3c34effeefa
Revises: ff96d1aa88d4
Create Date: 2025-01-23 10:23:06.786519

"""
from datetime import time
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd3c34effeefa'
down_revision: Union[str, None] = 'ff96d1aa88d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Frozen copies of the `gv.NycthemeralSpanMethod` and `gv.LightingMethod`
#  column types at the time of this revision
span_method_enum = sa.Enum("fixed", "mimic", name="nycthemeralspanmethod")
lighting_method_enum = sa.Enum("fixed", "elongate", name="lightingmethod")
# Frozen copy of the former `gv.LightingMethod`, which also held the span method
former_lighting_method_enum = sa.Enum(
    "fixed", "elongate", "mimic", name="lightingmethod")


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _set_aside_lighting_method_type(new_name: str) -> None:
    # Both versions of the PostgreSQL type are named "lightingmethod" and
    #  coexist while the data is converted: rename the one in use
    if _is_postgresql():
        op.execute(f"ALTER TYPE lightingmethod RENAME TO {new_name}")


def _create_enums(*enums: sa.Enum) -> None:
    # PostgreSQL doesn't create the enum types when adding a column
    if _is_postgresql():
        for enum in enums:
            enum.create(op.get_bind(), checkfirst=True)


def _drop_enum_types(*names: str) -> None:
    # PostgreSQL keeps the enum types when dropping the columns using them
    if _is_postgresql():
        for name in names:
            op.execute(f"DROP TYPE IF EXISTS {name}")


ecosystems = sa.table(
    "ecosystems",
    sa.column("uid", sa.String()),
    sa.column("day_start", sa.Time()),
    sa.column("night_start", sa.Time()),
)


def _get_lightings_table(method_enum: sa.Enum) -> sa.TableClause:
    return sa.table(
        "lightings",
        sa.column("ecosystem_uid", sa.String()),
        sa.column("method", method_enum),
        sa.column("span", span_method_enum),
        sa.column("lighting", lighting_method_enum),
        sa.column("day", sa.Time()),
        sa.column("night", sa.Time()),
    )


def upgrade_ecosystems() -> None:
    _set_aside_lighting_method_type("lightingmethod_former")
    _create_enums(span_method_enum, lighting_method_enum)

    # The new columns are NOT NULL: they need a server default to fill the
    #  existing rows
    with op.batch_alter_table("lightings") as batch_op:
        batch_op.add_column(sa.Column(
            "span", span_method_enum, nullable=False, server_default="fixed"))
        batch_op.add_column(sa.Column(
            "lighting", lighting_method_enum, nullable=False, server_default="fixed"))
        batch_op.add_column(sa.Column(
            "day", sa.Time(), nullable=False, server_default=time(8).isoformat()))
        batch_op.add_column(sa.Column(
            "night", sa.Time(), nullable=False, server_default=time(20).isoformat()))

    # Carry over the former method and the ecosystem's day and night times
    lightings = _get_lightings_table(former_lighting_method_enum)
    op.execute(
        lightings.update()
        .where(lightings.c.method == "mimic")
        .values(span="mimic")
    )
    op.execute(
        lightings.update()
        .where(lightings.c.method == "elongate")
        .values(lighting="elongate")
    )

    def ecosystem_time(column: str) -> sa.ScalarSelect:
        return (
            sa.select(ecosystems.c[column])
            .where(ecosystems.c.uid == lightings.c.ecosystem_uid)
            .scalar_subquery()
        )

    op.execute(
        lightings.update().values(
            day=sa.func.coalesce(ecosystem_time("day_start"), lightings.c.day),
            night=sa.func.coalesce(ecosystem_time("night_start"), lightings.c.night),
        )
    )

    with op.batch_alter_table("lightings") as batch_op:
        batch_op.drop_column("method")
    _drop_enum_types("lightingmethod_former")

    with op.batch_alter_table("ecosystems") as batch_op:
        batch_op.drop_column("day_start")
        batch_op.drop_column("night_start")

    op.rename_table("lightings", "nycthemeral_cycles")

def downgrade_ecosystems() -> None:
    _set_aside_lighting_method_type("lightingmethod_latter")
    _create_enums(former_lighting_method_enum)

    with op.batch_alter_table("ecosystems") as batch_op:
        batch_op.add_column(sa.Column(
            "day_start", sa.Time(), nullable=False, server_default=time(8).isoformat()))
        batch_op.add_column(sa.Column(
            "night_start", sa.Time(), nullable=False, server_default=time(20).isoformat()))

    # Rename first: the batch operations below target the former table name
    op.rename_table("nycthemeral_cycles", "lightings")

    with op.batch_alter_table("lightings") as batch_op:
        batch_op.add_column(sa.Column(
            "method", former_lighting_method_enum, nullable=False, server_default="fixed"))

    # Carry the method and the day and night times back. The former method
    #  can't hold both a mimicked span and an elongated lighting: mimic wins
    lightings = _get_lightings_table(former_lighting_method_enum)
    op.execute(
        lightings.update()
        .where(lightings.c.lighting == "elongate")
        .values(method="elongate")
    )
    op.execute(
        lightings.update()
        .where(lightings.c.span == "mimic")
        .values(method="mimic")
    )

    def lighting_time(column: str) -> sa.ScalarSelect:
        return (
            sa.select(lightings.c[column])
            .where(lightings.c.ecosystem_uid == ecosystems.c.uid)
            .scalar_subquery()
        )

    op.execute(
        ecosystems.update().values(
            day_start=sa.func.coalesce(lighting_time("day"), ecosystems.c.day_start),
            night_start=sa.func.coalesce(lighting_time("night"), ecosystems.c.night_start),
        )
    )

    with op.batch_alter_table("lightings") as batch_op:
        batch_op.drop_column("span")
        batch_op.drop_column("lighting")
        batch_op.drop_column("day")
        batch_op.drop_column("night")
    _drop_enum_types("lightingmethod_latter", "nycthemeralspanmethod")

    # First revision of 0.9.0: drop the tables `fill-db` created for it
    op.drop_table("chaos", if_exists=True)


def upgrade_app() -> None:
    pass

def downgrade_app() -> None:
    # First revision of 0.9.0: drop the tables `fill-db` created for it,
    #  children first
    for table_name in (
            "association_wiki_tag_article", "association_wiki_tag_picture",
            "association_wiki_tag_topic", "wiki_pictures", "wiki_tags",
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
