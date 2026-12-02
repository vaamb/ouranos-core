"""Catch up with DB model changes that shipped without a revision: the double
precision coordinates and alarm deltas (0.8.0), the sensor records unique
constraint without "value" (#241), the wiki tables rewritten in 0.9.0, the index on
`GaiaWarning.created_by` (#483) and the non-nullable `Association{...}` columns (#524)

Revision ID: 57224d5af0c4
Revises: c16fbde120fa
Create Date: 2026-12-02 21:58:41.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '57224d5af0c4'
down_revision: Union[str, None] = 'c16fbde120fa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


# Association tables and their columns that became non-nullable, per bind
ecosystems_associations: dict[str, dict[str, sa.types.TypeEngine]] = {
    "association_hardware_groups": {
        "ecosystem_uid": sa.String(length=8),
        "hardware_uid": sa.String(length=16),
        "group_name": sa.String(length=32),
    },
    "association_hardware_measures": {
        "hardware_uid": sa.String(length=16),
        "measure_id": sa.Integer(),
    },
    "association_hardware_plants": {
        "hardware_uid": sa.String(length=16),
        "plant_uid": sa.String(length=16),
    },
}

app_associations: dict[str, dict[str, sa.types.TypeEngine]] = {
    "association_user_recap": {
        "user_uid": sa.Integer(),
        "channel_id": sa.Integer(),
    },
    "association_wiki_tag_topic": {
        "tag_id": sa.Integer(),
        "topic_id": sa.Integer(),
    },
    "association_wiki_tag_article": {
        "tag_id": sa.Integer(),
        "article_id": sa.Integer(),
    },
    "association_wiki_tag_picture": {
        "tag_id": sa.Integer(),
        "picture_id": sa.Integer(),
    },
}


def set_associations_nullable(
        associations: dict[str, dict[str, sa.types.TypeEngine]],
        nullable: bool,
) -> None:
    inspector = sa.inspect(op.get_bind())
    for table_name, columns in associations.items():
        # Dropped by `drop_former_wiki_tables()`, `fill-db` recreates it
        if not inspector.has_table(table_name):
            continue
        if not nullable:
            # A row missing one of its ends links nothing
            table = sa.table(table_name, *(sa.column(column) for column in columns))
            op.execute(
                table.delete().where(
                    sa.or_(*(table.c[column].is_(None) for column in columns))
                )
            )
        with op.batch_alter_table(table_name) as batch_op:
            for column, type_ in columns.items():
                batch_op.alter_column(
                    column, existing_type=type_, nullable=nullable)


no_repost_columns = ["timestamp", "ecosystem_uid", "sensor_uid", "measure"]


def fix_no_repost_constraint(table_name: str) -> None:
    # Databases created before #241 have "value" in the constraint, so the upsert
    #  `ON CONFLICT (<no_repost_columns>)` matches no unique constraint
    inspector = sa.inspect(op.get_bind())
    constraint = next(
        (
            constraint
            for constraint in inspector.get_unique_constraints(table_name)
            if constraint["name"] == "_no_repost_constraint"
        ),
        None,
    )
    if constraint is not None and "value" not in constraint["column_names"]:
        return

    # Keep the first record of each set of duplicates. The kept ids go through a
    #  derived table: MySQL/MariaDB can't select from the table it deletes from
    table = sa.table(table_name, *(sa.column(column) for column in ("id", *no_repost_columns)))
    kept_ids = (
        sa.select(sa.func.min(table.c.id).label("id"))
        .group_by(*(table.c[column] for column in no_repost_columns))
        .subquery("kept_ids")
    )
    op.execute(table.delete().where(table.c.id.not_in(sa.select(kept_ids.c.id))))

    with op.batch_alter_table(table_name) as batch_op:
        if constraint is not None:
            batch_op.drop_constraint("_no_repost_constraint", type_="unique")
        batch_op.create_unique_constraint("_no_repost_constraint", no_repost_columns)


def fix_double_columns() -> None:
    # Databases created before 0.8.0 store these as single precision floats
    inspector = sa.inspect(op.get_bind())
    for table_name, columns in (("places", ("longitude", "latitude")), ("sensor_alarms", ("delta",))):
        types = {column["name"]: column["type"] for column in inspector.get_columns(table_name)}
        to_fix = [column for column in columns if not isinstance(types[column], sa.Double)]
        if not to_fix:
            continue
        with op.batch_alter_table(table_name) as batch_op:
            for column in to_fix:
                batch_op.alter_column(
                    column, existing_type=types[column], type_=sa.Double(),
                    existing_nullable=False)


def upgrade_ecosystems() -> None:
    fix_no_repost_constraint("sensor_records")
    fix_double_columns()

    # Databases created by `create_all()` since #483 already have the index
    inspector = sa.inspect(op.get_bind())
    indexes = {index["name"] for index in inspector.get_indexes("warnings")}
    if "ix_warnings_created_by" not in indexes:
        op.create_index("ix_warnings_created_by", "warnings", ["created_by"])

    set_associations_nullable(ecosystems_associations, nullable=False)

def downgrade_ecosystems() -> None:
    set_associations_nullable(ecosystems_associations, nullable=True)
    # The index and the unique constraint are kept: the models of the previous
    #  revision already declare them


# Wiki tables, children first. The wiki content lives in files, not in the DB
wiki_tables: tuple[str, ...] = (
    "association_wiki_tag_article", "association_wiki_tag_picture",
    "association_wiki_tag_topic", "wiki_articles_modifications",
    "wiki_articles_pictures", "wiki_pictures", "wiki_articles", "wiki_tags",
    "wiki_topics",
)


def drop_former_wiki_tables() -> None:
    # Databases created at 0.8.0 kept the wiki tables of before the 0.9.0
    #  rewrite, which no revision converted. Drop them so `fill-db` recreates
    #  them with the current layout
    inspector = sa.inspect(op.get_bind())
    if (
            inspector.has_table("wiki_articles")
            # The former layout links the articles to their topic by id
            and "topic_name" not in {
                column["name"] for column in inspector.get_columns("wiki_articles")
            }
    ):
        for table_name in wiki_tables:
            op.drop_table(table_name, if_exists=True)
    else:
        # Left over by the rewrite, no model uses it anymore
        op.drop_table("wiki_articles_pictures", if_exists=True)


def upgrade_app() -> None:
    drop_former_wiki_tables()
    set_associations_nullable(app_associations, nullable=False)

def downgrade_app() -> None:
    set_associations_nullable(app_associations, nullable=True)


def upgrade_system() -> None:
    pass

def downgrade_system() -> None:
    pass


def upgrade_archive() -> None:
    fix_no_repost_constraint("sensor_records_archive")

def downgrade_archive() -> None:
    pass
