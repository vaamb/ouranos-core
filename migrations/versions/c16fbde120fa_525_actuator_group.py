"""Scope hardware groups to their ecosystem and key actuator states and records
by actuator group instead of hardware type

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

# Tables whose `(ecosystem_uid, <column>)` reference `hardware_groups`, with the
#  name of that foreign key
group_foreign_keys: list[tuple[str, str, str]] = [
    ("association_hardware_groups", "group_name",
     "fk_association_hardware_groups_hardware_groups"),
    ("environment_parameters", "linked_actuator_group_increase_name",
     "fk_environment_parameters_increase_hardware_groups"),
    ("environment_parameters", "linked_actuator_group_decrease_name",
     "fk_environment_parameters_decrease_hardware_groups"),
    ("weather_events", "linked_actuator_group_name",
     "fk_weather_events_actuator_hardware_groups"),
    ("actuator_states", "group", "fk_actuator_states_hardware_groups"),
    ("actuator_records", "group", "fk_actuator_records_hardware_groups"),
]

# Rows computed by Gaia and sent again on its next connection: they are dropped
#  instead of converted
gaia_computed_tables: tuple[str, ...] = (
    "association_hardware_groups",
    "actuator_states",
    "hardware_groups",
)


def get_table(name: str, *columns: str) -> sa.TableClause:
    return sa.table(name, *(sa.column(column) for column in columns))


def get_foreign_key_names(table_name: str, column: str) -> list[str]:
    # The names of the former foreign keys depend on how the table was created
    #  (`create_all()` naming convention or a former revision), look them up
    inspector = sa.inspect(op.get_bind())
    return [
        foreign_key["name"]
        for foreign_key in inspector.get_foreign_keys(table_name)
        if foreign_key["name"] and column in foreign_key["constrained_columns"]
    ]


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
    # Unlink the climate parameters first: their foreign keys to
    #  `hardware_groups.id` still exist and would block the deletion below
    environment_parameters = get_table(
        "environment_parameters",
        "linked_actuator_group_increase_id", "linked_actuator_group_decrease_id")
    op.execute(environment_parameters.update().values(
        linked_actuator_group_increase_id=None,
        linked_actuator_group_decrease_id=None,
    ))
    # Groups, their links and the actuator states are computed by Gaia and sent
    #  again on its next connection: drop them instead of converting them
    for table_name in gaia_computed_tables:
        op.execute(get_table(table_name).delete())
    weather_events = get_table("weather_events", "linked_actuator")
    op.execute(weather_events.update().values(linked_actuator=None))
    # Actuator records are history: their former hardware type becomes their group
    actuator_records = get_table("actuator_records", "ecosystem_uid", "type")
    used_groups: list[tuple[str, str]] = sorted(
        (row.ecosystem_uid, row.type)
        for row in bind.execute(sa.select(actuator_records).distinct())
    )

    # Link the hardware to the groups by (ecosystem, name)
    foreign_keys = get_foreign_key_names("association_hardware_groups", "group_id")
    # MySQL/MariaDB require an index on the foreign key columns, and the unique
    #  constraint dropped below is the only one covering "hardware_uid". The index
    #  is kept by the downgrade, so it might already exist
    if bind.dialect.name in ("mariadb", "mysql"):
        index_name = "fk_association_hardware_groups_hardware_uid_hardware"
        indexes = sa.inspect(bind).get_indexes("association_hardware_groups")
        if index_name not in {index["name"] for index in indexes}:
            op.create_index(index_name, "association_hardware_groups", ["hardware_uid"])
    with op.batch_alter_table("association_hardware_groups") as batch_op:
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        batch_op.drop_constraint("uq_hardware_uid_group_id", type_="unique")
        batch_op.drop_column("group_id")
        batch_op.add_column(sa.Column("ecosystem_uid", sa.String(length=8), nullable=True))
        batch_op.add_column(sa.Column("group_name", sa.String(length=32), nullable=True))
    # In its own batch: SQLite skips a constraint on a column added in the same batch
    with op.batch_alter_table("association_hardware_groups") as batch_op:
        batch_op.create_unique_constraint(
            "uq_ecosystem_uid_hardware_uid_group_name",
            ["ecosystem_uid", "hardware_uid", "group_name"],
        )
        batch_op.create_foreign_key(
            "fk_association_hardware_groups_ecosystem_uid_ecosystems",
            "ecosystems", ["ecosystem_uid"], ["uid"],
        )

    # Link the climate parameters to the groups by name
    foreign_keys = [
        name
        for direction in ("increase", "decrease")
        for name in get_foreign_key_names(
            "environment_parameters", f"linked_actuator_group_{direction}_id")
    ]
    with op.batch_alter_table("environment_parameters") as batch_op:
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        for direction in ("increase", "decrease"):
            batch_op.drop_column(f"linked_actuator_group_{direction}_id")
            batch_op.add_column(sa.Column(
                f"linked_actuator_group_{direction}_name", sa.String(length=32),
                nullable=True))

    # Link the weather events to the groups by name
    with op.batch_alter_table("weather_events") as batch_op:
        batch_op.alter_column(
            "linked_actuator",
            existing_type=sa.String(length=16),
            type_=sa.String(length=32),
            existing_nullable=True,
        )
        batch_op.alter_column(
            "linked_actuator",
            new_column_name="linked_actuator_group_name",
            existing_type=sa.String(length=32),
            existing_nullable=True,
        )

    # Scope the groups to their ecosystem
    with op.batch_alter_table("hardware_groups") as batch_op:
        batch_op.drop_constraint("uq_hardware_groups_name", type_="unique")
        # Also drops the primary key
        batch_op.drop_column("id")
        batch_op.add_column(sa.Column("ecosystem_uid", sa.String(length=8), nullable=False))
        batch_op.create_primary_key("pk_hardware_groups", ["ecosystem_uid", "name"])
        batch_op.create_foreign_key(
            "fk_hardware_groups_ecosystem_uid_ecosystems",
            "ecosystems", ["ecosystem_uid"], ["uid"],
        )
    if used_groups:
        op.bulk_insert(
            get_table("hardware_groups", "ecosystem_uid", "name"),
            [
                {"ecosystem_uid": ecosystem_uid, "name": name}
                for ecosystem_uid, name in used_groups
            ],
        )

    # Actuator states and records go from hardware type to group
    foreign_keys = get_foreign_key_names("actuator_states", "ecosystem_uid")
    with op.batch_alter_table("actuator_states") as batch_op:
        # Superseded by the foreign key to `hardware_groups`
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        actuators_type_to_group(batch_op)

    with op.batch_alter_table("actuator_records") as batch_op:
        actuators_type_to_group(batch_op)
    # Outside the batch: SQLite can't index a column renamed in the same batch
    op.create_index("ix_actuator_records_group", "actuator_records", ["group"])

    # In their own batch: SQLite skips a constraint on a column added or renamed
    #  in the same batch
    for table_name, column, name in group_foreign_keys:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.create_foreign_key(
                name, "hardware_groups",
                ["ecosystem_uid", column], ["ecosystem_uid", "name"],
            )

def downgrade_ecosystems() -> None:
    for table_name, _, name in group_foreign_keys:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_constraint(name, type_="foreignkey")

    # Groups, their links and the actuator states are computed by Gaia and sent
    #  again on its next connection: drop them instead of converting them
    for table_name in gaia_computed_tables:
        op.execute(get_table(table_name).delete())
    weather_events = get_table("weather_events", "linked_actuator_group_name")
    op.execute(weather_events.update().values(linked_actuator_group_name=None))
    # Records of a custom group have no hardware type to go back to
    actuator_records = get_table("actuator_records", "group")
    op.execute(
        actuator_records.delete()
        .where(actuator_records.c.group.not_in(hardware_type_values))
    )

    # Actuator states and records go back from group to hardware type
    op.drop_index("ix_actuator_records_group", table_name="actuator_records")
    with op.batch_alter_table("actuator_records") as batch_op:
        actuators_group_to_type(batch_op)

    with op.batch_alter_table("actuator_states") as batch_op:
        actuators_group_to_type(batch_op)
        batch_op.create_foreign_key(
            "fk_actuator_states_ecosystem_uid_ecosystems",
            "ecosystems", ["ecosystem_uid"], ["uid"],
        )

    # Share the groups between the ecosystems
    #  The new `id` needs a default, like the `create_all()` one: SQLite's
    #  rowid provides it, PostgreSQL and MySQL/MariaDB need it explicitly
    dialect_name = op.get_bind().dialect.name
    id_args = (sa.Identity(),) if dialect_name == "postgresql" else ()
    with op.batch_alter_table("hardware_groups") as batch_op:
        batch_op.drop_constraint(
            "fk_hardware_groups_ecosystem_uid_ecosystems", type_="foreignkey")
        batch_op.drop_constraint("pk_hardware_groups", type_="primary")
        batch_op.drop_column("ecosystem_uid")
        batch_op.add_column(sa.Column("id", sa.Integer(), *id_args, nullable=False))
        batch_op.create_primary_key("pk_hardware_groups", ["id"])
        batch_op.create_unique_constraint("uq_hardware_groups_name", ["name"])
    if dialect_name in ("mysql", "mariadb"):
        # AUTO_INCREMENT requires the column to be a key, so set it once the
        #  primary key exists
        op.alter_column(
            "hardware_groups", "id",
            existing_type=sa.Integer(),
            existing_nullable=False,
            autoincrement=True,
        )

    # Link the weather events to an actuator by name
    with op.batch_alter_table("weather_events") as batch_op:
        batch_op.alter_column(
            "linked_actuator_group_name",
            existing_type=sa.String(length=32),
            type_=sa.String(length=16),
            existing_nullable=True,
        )
        batch_op.alter_column(
            "linked_actuator_group_name",
            new_column_name="linked_actuator",
            existing_type=sa.String(length=16),
            existing_nullable=True,
        )

    # Link the climate parameters to the groups by id
    with op.batch_alter_table("environment_parameters") as batch_op:
        for direction in ("increase", "decrease"):
            batch_op.drop_column(f"linked_actuator_group_{direction}_name")
            batch_op.add_column(sa.Column(
                f"linked_actuator_group_{direction}_id", sa.Integer(), nullable=True))
    # In its own batch: SQLite skips a constraint on a column added in the same batch
    with op.batch_alter_table("environment_parameters") as batch_op:
        for direction in ("increase", "decrease"):
            batch_op.create_foreign_key(
                # `op.f()`: too long for PostgreSQL, truncated like `create_all()` does
                op.f(f"fk_environment_parameters_linked_actuator_group_{direction}_id_hardware_groups"),
                "hardware_groups", [f"linked_actuator_group_{direction}_id"], ["id"],
            )

    # Link the hardware to the groups by id
    with op.batch_alter_table("association_hardware_groups") as batch_op:
        batch_op.drop_constraint(
            "uq_ecosystem_uid_hardware_uid_group_name", type_="unique")
        batch_op.drop_constraint(
            "fk_association_hardware_groups_ecosystem_uid_ecosystems", type_="foreignkey")
        batch_op.drop_column("ecosystem_uid")
        batch_op.drop_column("group_name")
        batch_op.add_column(sa.Column("group_id", sa.Integer(), nullable=True))
    # In its own batch: SQLite skips a constraint on a column added in the same batch
    with op.batch_alter_table("association_hardware_groups") as batch_op:
        batch_op.create_unique_constraint(
            "uq_hardware_uid_group_id", ["hardware_uid", "group_id"])
        batch_op.create_foreign_key(
            "fk_association_hardware_groups_group_id_hardware_groups",
            "hardware_groups", ["group_id"], ["id"],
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
    with op.batch_alter_table("actuator_records_archive") as batch_op:
        actuators_type_to_group(batch_op)
    # Outside the batch: SQLite can't index a column renamed in the same batch
    op.create_index(
        "ix_actuator_records_archive_group", "actuator_records_archive", ["group"])

def downgrade_archive() -> None:
    # Rows of a custom group have no hardware type to go back to
    table = get_table("actuator_records_archive", "group")
    op.execute(
        table.delete().where(table.c.group.not_in(hardware_type_values))
    )

    op.drop_index(
        "ix_actuator_records_archive_group", table_name="actuator_records_archive")
    with op.batch_alter_table("actuator_records_archive") as batch_op:
        actuators_group_to_type(batch_op)
