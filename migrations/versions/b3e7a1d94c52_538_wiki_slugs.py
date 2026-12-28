"""Identify the wiki tags, topics, articles and pictures by their slug and store the
articles and templates content in the database. The content of the existing ones
isn't imported from their files, which are left untouched, and their modifications
are dropped: `fill-db` creates the table of the article versions

Revision ID: b3e7a1d94c52
Revises: 5d49ca4c0120
Create Date: 2026-12-28 16:40:12.000000

"""
from itertools import count
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b3e7a1d94c52'
down_revision: Union[str, None] = '5d49ca4c0120'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade(engine_name: str) -> None:
    globals()["upgrade_%s" % engine_name]()

def downgrade(engine_name: str) -> None:
    globals()["downgrade_%s" % engine_name]()


# The default `WIKI_DIR`, relative to the static dir
WIKI_DIR = "wiki"
NAME_LENGTH = 64

users = sa.table("users", sa.column("id"))
topics = sa.table(
    "wiki_topics",
    *(sa.column(name) for name in ("id", "name", "slug", "description", "path")))
articles = sa.table(
    "wiki_articles",
    *(sa.column(name) for name in (
        "id", "topic_name", "topic_slug", "name", "slug", "author_id", "timestamp",
        "version", "description", "content", "path")),
    sa.column("status", sa.Boolean()))
pictures = sa.table(
    "wiki_pictures",
    *(sa.column(name) for name in (
        "id", "article_id", "slug", "author_id", "timestamp", "hash", "extension",
        "description", "path")))
modifications = sa.table(
    "wiki_articles_modifications",
    *(sa.column(name) for name in ("article_id", "version", "timestamp", "author_id")))


def get_foreign_keys(table_name: str, *columns: str) -> list[str]:
    return [
        foreign_key["name"]
        for foreign_key in sa.inspect(op.get_bind()).get_foreign_keys(table_name)
        if foreign_key["name"] and foreign_key["constrained_columns"][0] in columns
    ]


def make_unique(table_name: str, scope: str | None, column: str) -> None:
    # Append a number to the values found several times in the same scope. The
    #  active rows are the first to keep their value (the tags have no status)
    columns = ["id", column] if scope is None else ["id", column, scope]
    table = sa.table(table_name, *(sa.column(name) for name in columns))
    order_by = [table.c.id]
    if table_name != "wiki_tags":
        order_by.insert(0, sa.column("status", sa.Boolean()).desc())
    rows = op.get_bind().execute(sa.select(table).order_by(*order_by)).mappings().all()

    def get_key(row, value: str) -> tuple:
        return None if scope is None else row[scope], value

    taken = {get_key(row, row[column]) for row in rows}
    seen = set()
    for row in rows:
        key = get_key(row, row[column])
        if key not in seen:
            seen.add(key)
            continue
        for number in count(2):
            suffix = f"_{number}"
            value = f"{row[column][:NAME_LENGTH - len(suffix)]}{suffix}"
            if get_key(row, value) not in taken:
                break
        taken.add(get_key(row, value))
        op.execute(table.update().where(table.c.id == row["id"]).values({column: value}))


def truncate_description(table: sa.TableClause) -> None:
    op.execute(
        table.update()
        .where(sa.func.length(table.c.description) > 512)
        .values(description=sa.func.substr(table.c.description, 1, 512))
    )


def upgrade_ecosystems() -> None:
    pass

def downgrade_ecosystems() -> None:
    pass


# In each table, the constraints on the new columns are created in their own batch:
#  SQLite skips a constraint on a column added in the same batch
def upgrade_articles() -> None:
    foreign_keys = get_foreign_keys("wiki_articles", "topic_name")
    with op.batch_alter_table("wiki_articles") as batch_op:
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        batch_op.drop_constraint("uq_wiki_articles_name", type_="unique")
        batch_op.drop_column("topic_name")
        batch_op.drop_column("path")
        batch_op.alter_column(
            "description", existing_type=sa.String(length=512), type_=sa.Text(),
            existing_nullable=True)
        batch_op.add_column(sa.Column("author_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("timestamp", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("version", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("content", sa.Text(), nullable=True))

    # The content is not imported, so the articles restart at version 1. Only their
    #  last author and date are kept
    def last(column: str) -> sa.ScalarSelect:
        return (
            sa.select(modifications.c[column])
            .where(modifications.c.article_id == articles.c.id)
            .order_by(modifications.c.version.desc())
            .limit(1)
            .scalar_subquery()
        )

    first_user = sa.select(sa.func.min(users.c.id)).scalar_subquery()
    op.execute(
        articles.update().values(
            author_id=sa.func.coalesce(last("author_id"), first_user),
            timestamp=sa.func.coalesce(last("timestamp"), sa.func.current_timestamp()),
            version=1,
            content="",
        )
    )
    make_unique("wiki_articles", "topic_slug", "slug")

    with op.batch_alter_table("wiki_articles") as batch_op:
        batch_op.alter_column("author_id", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("timestamp", existing_type=sa.DateTime(), nullable=False)
        batch_op.alter_column("version", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("content", existing_type=sa.Text(), nullable=False)
        batch_op.create_unique_constraint("uq_wiki_articles_slug", ["topic_slug", "slug"])
        batch_op.create_foreign_key(
            op.f("fk_wiki_articles_topic_slug_wiki_topics"),
            "wiki_topics", ["topic_slug"], ["slug"])
        batch_op.create_foreign_key(
            op.f("fk_wiki_articles_author_id_users"), "users", ["author_id"], ["id"])


def upgrade_tags() -> None:
    with op.batch_alter_table("wiki_tags") as batch_op:
        batch_op.drop_constraint(op.f("uq_wiki_tags_name"), type_="unique")


def upgrade_topics() -> None:
    with op.batch_alter_table("wiki_topics") as batch_op:
        batch_op.drop_constraint(op.f("uq_wiki_topics_name"), type_="unique")
        batch_op.drop_column("path")
        batch_op.alter_column(
            "description", existing_type=sa.String(length=512), type_=sa.Text(),
            existing_nullable=True)
        batch_op.add_column(sa.Column("template", sa.Text(), nullable=True))


def drop_modifications() -> None:
    op.drop_table("wiki_articles_modifications")
    # PostgreSQL keeps the enum type once its table is dropped
    sa.Enum(name="modificationtype").drop(op.get_bind(), checkfirst=True)


def upgrade_pictures() -> None:
    with op.batch_alter_table("wiki_pictures") as batch_op:
        batch_op.alter_column(
            "description", existing_type=sa.String(length=512), type_=sa.Text(),
            existing_nullable=True)
        batch_op.add_column(sa.Column("author_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("timestamp", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("hash", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("extension", sa.String(length=8), nullable=True))

    # The author and date of the pictures were not stored: use their article's
    def from_article(column: str) -> sa.ScalarSelect:
        return (
            sa.select(articles.c[column])
            .where(articles.c.id == pictures.c.article_id)
            .scalar_subquery()
        )

    op.execute(
        pictures.update().values(
            author_id=from_article("author_id"),
            timestamp=from_article("timestamp"),
            hash="",
        )
    )
    rows = op.get_bind().execute(sa.select(pictures.c.id, pictures.c.path)).all()
    for id_, path in rows:
        op.execute(
            pictures.update()
            .where(pictures.c.id == id_)
            .values(extension=path.rpartition(".")[2].lower())
        )
    make_unique("wiki_pictures", "article_id", "slug")

    with op.batch_alter_table("wiki_pictures") as batch_op:
        batch_op.drop_column("path")
        batch_op.alter_column("author_id", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("timestamp", existing_type=sa.DateTime(), nullable=False)
        batch_op.alter_column("hash", existing_type=sa.String(length=64), nullable=False)
        batch_op.alter_column("extension", existing_type=sa.String(length=8), nullable=False)
        # Created before the former one is dropped: MySQL/MariaDB always need an
        #  index for the foreign key
        batch_op.create_unique_constraint(
            "uq_wiki_pictures_article_id", ["article_id", "slug"])
        batch_op.drop_constraint("uq_wiki_pictures_name", type_="unique")
        batch_op.create_foreign_key(
            op.f("fk_wiki_pictures_author_id_users"), "users", ["author_id"], ["id"])


def upgrade_app() -> None:
    # Dropped by `57224d5af0c4` on the oldest databases, `fill-db` recreates them
    if not sa.inspect(op.get_bind()).has_table("wiki_articles"):
        return
    upgrade_tags()
    upgrade_articles()  # Before the topics, whose name it references
    upgrade_topics()
    drop_modifications()
    upgrade_pictures()


def get_articles_path() -> dict[int, str]:
    rows = op.get_bind().execute(
        sa.select(articles.c.id, articles.c.topic_slug, articles.c.slug)
    ).all()
    return {id_: f"{WIKI_DIR}/{topic_slug}/{slug}" for id_, topic_slug, slug in rows}


def downgrade_pictures() -> None:
    make_unique("wiki_pictures", "article_id", "name")
    truncate_description(pictures)
    foreign_keys = get_foreign_keys("wiki_pictures", "author_id")
    with op.batch_alter_table("wiki_pictures") as batch_op:
        batch_op.add_column(sa.Column("path", sa.String(length=512), nullable=True))

    articles_path = get_articles_path()
    rows = op.get_bind().execute(
        sa.select(
            pictures.c.id, pictures.c.article_id, pictures.c.slug, pictures.c.hash,
            pictures.c.extension)
    ).all()
    for id_, article_id, slug, hash_, extension in rows:
        # Only the pictures created since the upgrade have a hash
        stem = f"{WIKI_DIR}/{hash_}" if hash_ else f"{articles_path[article_id]}/{slug}"
        op.execute(
            pictures.update()
            .where(pictures.c.id == id_)
            .values(path=f"{stem}.{extension}")
        )

    with op.batch_alter_table("wiki_pictures") as batch_op:
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        batch_op.create_unique_constraint("uq_wiki_pictures_name", ["article_id", "name"])
        batch_op.drop_constraint("uq_wiki_pictures_article_id", type_="unique")
        batch_op.alter_column("path", existing_type=sa.String(length=512), nullable=False)
        batch_op.alter_column(
            "description", existing_type=sa.Text(), type_=sa.String(length=512),
            existing_nullable=True)
        for column in ("author_id", "timestamp", "hash", "extension"):
            batch_op.drop_column(column)


def downgrade_tags() -> None:
    make_unique("wiki_tags", None, "name")
    with op.batch_alter_table("wiki_tags") as batch_op:
        batch_op.create_unique_constraint(op.f("uq_wiki_tags_name"), ["name"])


def downgrade_topics() -> None:
    make_unique("wiki_topics", None, "name")
    truncate_description(topics)
    with op.batch_alter_table("wiki_topics") as batch_op:
        batch_op.add_column(sa.Column("path", sa.String(length=512), nullable=True))
    rows = op.get_bind().execute(sa.select(topics.c.id, topics.c.slug)).all()
    for id_, slug in rows:
        op.execute(
            topics.update().where(topics.c.id == id_).values(path=f"{WIKI_DIR}/{slug}"))
    with op.batch_alter_table("wiki_topics") as batch_op:
        batch_op.drop_column("template")
        batch_op.alter_column("path", existing_type=sa.String(length=512), nullable=False)
        batch_op.alter_column(
            "description", existing_type=sa.Text(), type_=sa.String(length=512),
            existing_nullable=True)
        batch_op.create_unique_constraint(op.f("uq_wiki_topics_name"), ["name"])


def downgrade_articles() -> None:
    make_unique("wiki_articles", "topic_slug", "name")
    truncate_description(articles)
    articles_path = get_articles_path()
    foreign_keys = get_foreign_keys("wiki_articles", "topic_slug", "author_id")
    with op.batch_alter_table("wiki_articles") as batch_op:
        for name in foreign_keys:
            batch_op.drop_constraint(name, type_="foreignkey")
        batch_op.drop_constraint("uq_wiki_articles_slug", type_="unique")
        batch_op.add_column(
            sa.Column("topic_name", sa.String(length=NAME_LENGTH), nullable=True))
        batch_op.add_column(sa.Column("path", sa.String(length=512), nullable=True))
        batch_op.alter_column(
            "description", existing_type=sa.Text(), type_=sa.String(length=512),
            existing_nullable=True)
        for column in ("author_id", "timestamp", "version", "content"):
            batch_op.drop_column(column)

    op.execute(
        articles.update().values(
            topic_name=sa.select(topics.c.name)
            .where(topics.c.slug == articles.c.topic_slug)
            .scalar_subquery()
        )
    )
    for id_, path in articles_path.items():
        op.execute(articles.update().where(articles.c.id == id_).values(path=path))

    with op.batch_alter_table("wiki_articles") as batch_op:
        batch_op.alter_column(
            "topic_name", existing_type=sa.String(length=NAME_LENGTH), nullable=False)
        batch_op.alter_column("path", existing_type=sa.String(length=512), nullable=False)
        batch_op.create_unique_constraint("uq_wiki_articles_name", ["topic_name", "name"])
        batch_op.create_foreign_key(
            op.f("fk_wiki_articles_topic_name_wiki_topics"),
            "wiki_topics", ["topic_name"], ["name"])


def downgrade_app() -> None:
    # The content stored in the database is lost, the former files are used again.
    #  `fill-db` recreates the table of the modifications, empty
    op.drop_table("wiki_articles_versions", if_exists=True)
    downgrade_pictures()
    downgrade_topics()  # Before the articles, which reference its name
    downgrade_articles()
    downgrade_tags()


def upgrade_system() -> None:
    pass

def downgrade_system() -> None:
    pass


def upgrade_archive() -> None:
    pass

def downgrade_archive() -> None:
    pass
