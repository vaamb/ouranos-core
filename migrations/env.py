import asyncio
import logging
from logging.config import fileConfig
import typing as t

from sqlalchemy import MetaData
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context
from alembic.util import CommandError

import ouranos
from ouranos import db
from ouranos.core.config import get_db_dir
from ouranos.core.database.models import (  # noqa: F401
    app, archives, gaia, logging as logging_models, system)


if t.TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)
logger = logging.getLogger("alembic.env")


ouranos_cfg = ouranos.setup_config()
db.init(ouranos_cfg)


# Inject database names in the config
base_bind = "ecosystems"
binds_keys = [
    base_bind,
    *[bind for bind in db.config.binds.keys() if bind != "transient"]
]

config.set_main_option("databases", ",".join(binds_keys))


# Inject URIs in the config and gather the metadata of each database
create_db_dir = False
target_metadata = {}
for name in binds_keys:
    bind_key = None if name == base_bind else name

    uri = db.get_uri_for_bind(bind_key)  # Will print a warning for "ecosystems" which is the default DB
    if "sqlite" in uri:
        create_db_dir = True
    config.set_section_option(name, "sqlalchemy.url", uri)

    target_metadata[name] = MetaData()
    for table in db.get_tables_for_bind(bind_key):
        table.to_metadata(target_metadata[name])

if create_db_dir:
    get_db_dir()


# Restrict the command to some databases with
#   alembic -x db=archive upgrade head
#   alembic -x db=app,system current
selected = context.get_x_argument(as_dictionary=True).get("db")
if selected is not None:
    selected_keys = [name.strip() for name in selected.split(",")]
    for name in selected_keys:
        if name not in binds_keys:
            raise CommandError(
                f"Unknown database '{name}', choose from: {', '.join(binds_keys)}"
            )
    binds_keys = selected_keys


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    engines = {}
    for name in binds_keys:
        engines[name] = rec = {}
        rec["url"] = context.config.get_section_option(name, "sqlalchemy.url")

    for name, rec in engines.items():
        logger.info("Migrating database %s" % name)
        file_ = "%s.sql" % name
        logger.info("Writing output to %s" % file_)
        with open(file_, "w") as buffer:
            context.configure(
                url=rec["url"],
                output_buffer=buffer,
                target_metadata=target_metadata.get(name),
                literal_binds=True,
                dialect_opts={"paramstyle": "named"},
            )
            with context.begin_transaction():
                context.run_migrations(engine_name=name)


def configure_context(name: str, connection: Connection, **kwargs: t.Any) -> None:
    context.configure(
        connection=connection,
        upgrade_token="%s_upgrades" % name,
        downgrade_token="%s_downgrades" % name,
        target_metadata=target_metadata.get(name),
        **kwargs,
    )


def do_run_migrations(_connection: Connection, engines: dict) -> None:
    """Migrate all the databases one revision at a time, rather than one database
    at a time. Each database is committed as soon as its step succeeds: SQLite and
    MySQL/MariaDB don't roll back schema changes, so rolling back the databases
    already migrated would only make their `alembic_version` wrong.
    """
    # The connections have been opened in `run_async_migrations()` and stored in the
    # engines dict
    connections: dict[str, Connection] = {
        name: rec["connection"].sync_connection
        for name, rec in engines.items()
    }
    # The steps (one per revision) each database has to run
    steps: dict[str, list] = {}

    try:
        # First gather the steps, without running them. Commands without any step,
        # such as `current` or `revision --autogenerate`, do all their work here
        get_steps = None
        for name, connection in connections.items():
            logger.info("Checking database %s" % name)
            with connection.begin():
                configure_context(name, connection)
                if get_steps is None:
                    # The function set by the alembic command. Read it only once, as
                    # `fn` replaces it for all the following calls
                    get_steps = context.get_context().opts["fn"]

                def gather_steps(heads, migration_context, name=name):
                    steps[name] = list(get_steps(heads, migration_context))
                    return []

                configure_context(name, connection, fn=gather_steps)
                context.run_migrations(engine_name=name)

        # Then run them. The databases share the same target, so count the steps from
        # the end: the databases that are late catch up with the others first
        for remaining in range(max(len(s) for s in steps.values()), 0, -1):
            for name, connection in connections.items():
                if len(steps[name]) < remaining:
                    continue
                logger.info("Migrating database %s" % name)
                step = steps[name][-remaining]
                with connection.begin():
                    def run_one_step(*_, step=step):
                        return [step]

                    configure_context(name, connection, fn=run_one_step)
                    context.run_migrations(engine_name=name)
    finally:
        for connection in connections.values():
            connection.close()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.
    """
    engines = {}
    for name in binds_keys:
        engines[name] = rec = {}
        rec["engine"]: AsyncEngine = async_engine_from_config(
            context.config.get_section(name, {}),
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )

    for name, rec in engines.items():
        engine: AsyncEngine = rec["engine"]
        rec["connection"] = conn = engine.connect()
        await conn.start()

    # Run migration inside a greenlet spawn
    await engines[binds_keys[0]]["connection"].run_sync(do_run_migrations, engines)

    for rec in engines.values():
        await rec["connection"].close()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.
    """
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
