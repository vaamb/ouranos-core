from hashlib import sha256
import struct
import zlib

from fastapi.testclient import TestClient
import numpy as np
import pytest

from sqlalchemy_wrapper import AsyncSQLAlchemyWrapper

from ouranos import json
from ouranos.core.database.models.app import (
    ServiceName, WikiArticle, WikiArticleVersion, WikiPicture, WikiTag, WikiTopic)
from ouranos.core.utils import decode_image, get_image_type, slugify

from tests.data.app import (
    wiki_article_content, wiki_article_name, wiki_article_slug,
    wiki_picture_array, wiki_picture_content, wiki_picture_name, wiki_topic_name,
    wiki_topic_slug)
from tests.data.auth import admin, operator
from tests.class_fixtures import ServicesEnabled, UsersAware, WikiAware


@pytest.mark.asyncio
class TestWikiTopics(ServicesEnabled, UsersAware, WikiAware):
    _services = [ServiceName.wiki]

    async def test_get_multiple(self, client: TestClient, db: AsyncSQLAlchemyWrapper):
        response = client.get("/api/app/services/wiki/topics")
        assert response.status_code == 200

        data = json.loads(response.text)
        topic = data[0]
        async with db.scoped_session() as session:
            topics = await WikiTopic.get_multiple(session)
            assert topic["name"] == topics[0].name

    async def test_create_failure_anon(self, client: TestClient):
        response = client.post("/api/app/services/wiki/topics/u")
        assert response.status_code == 403

    async def test_create_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper
    ):
        # Run test
        name = "Test topic"
        slug = slugify(name)
        payload = {
            "name": name
        }
        response = client_operator.post(
            "/api/app/services/wiki/topics/u",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            topics = await WikiTopic.get_multiple(session)
            assert name in [topic.name for topic in topics]

        # Clean up test
        async with db.scoped_session() as session:
            await WikiTopic.delete(session, slug=slug)

    async def test_create_failure_payload(self, client_operator: TestClient):
        # No slug can be generated from the name
        response = client_operator.post(
            "/api/app/services/wiki/topics/u",
            json={"name": "?!"},
        )
        assert response.status_code == 422

    async def test_create_failure_duplicate(self, client_operator: TestClient):
        response = client_operator.post(
            "/api/app/services/wiki/topics/u",
            json={"name": wiki_topic_name},
        )
        assert response.status_code == 422
        # The database error isn't leaked
        assert json.loads(response.text)["detail"] == (
            f"The wiki topic '{wiki_topic_name}' already exists")

    async def test_create_failure_unexpected(
            self,
            client_operator_no_raise: TestClient,
            db: AsyncSQLAlchemyWrapper,
            monkeypatch: pytest.MonkeyPatch,
    ):
        async def attach_tags(*args, **kwargs):
            raise ValueError("some internal details")

        # The topic is already inserted when its tags are attached
        monkeypatch.setattr(WikiTopic, "attach_tags", attach_tags)
        name = "Doomed topic"
        response = client_operator_no_raise.post(
            "/api/app/services/wiki/topics/u",
            json={"name": name, "tags": ["plants"]},
        )
        assert response.status_code == 500
        assert "some internal details" not in response.text

        async with db.scoped_session() as session:
            assert await WikiTopic.get(session, slug=slugify(name)) is None

    async def test_get_articles_for_topic(self, client: TestClient):
        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/articles")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert len(data) == 1
        assert wiki_article_name in [article["name"] for article in data]

    async def test_delete_failure_anon(self, client: TestClient):
        response = client.delete(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}")
        assert response.status_code == 403

    async def test_delete_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "To delete topic"
        slug = slugify(name)
        # Setup test
        async with db.scoped_session() as session:
            await WikiTopic.create(session, name=name)

        # Run test
        response = client_operator.delete(
            f"/api/app/services/wiki/topics/u/{slug}")
        assert response.status_code == 200

        async with db.scoped_session() as session:
            topics = await WikiTopic.get_multiple(session)
            assert len(topics) == 1

    async def test_get_template(self, client: TestClient):
        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/template")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data == wiki_article_content

    async def test_set_template_failure_anon(self, client: TestClient):
        response = client.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/template")
        assert response.status_code == 403

    async def test_set_template_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        template = "Test new template"
        payload = {
            "content": template
        }
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/template",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            topic = await WikiTopic.get(session, slug=wiki_topic_slug)
            topic_template = await topic.get_template()
            assert topic_template == template

    async def test_upload_template_failure_payload(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/template/upload_file",
            files={"file": ("template.md", b"\xff not utf-8")},
        )
        assert response.status_code == 422

    async def test_update_failure_anon(self, client: TestClient):
        response = client.put(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}")
        assert response.status_code == 403

    async def test_update_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        description = "Updated topic description"
        payload = {
            "description": description,
        }
        response = client_operator.put(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            topic = await WikiTopic.get(session, slug=wiki_topic_slug)
            assert topic.description == description


@pytest.mark.asyncio
class TestWikiTags(ServicesEnabled, UsersAware, WikiAware):
    _services = [ServiceName.wiki]

    async def test_get_multiple_empty(self, client: TestClient):
        response = client.get("/api/app/services/wiki/tags")
        assert response.status_code == 200
        assert json.loads(response.text) == []

    async def test_create_failure_anon(self, client: TestClient):
        response = client.post("/api/app/services/wiki/tags/u")
        assert response.status_code == 403

    async def test_create_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "plants"
        slug = slugify(name)
        description = "Everything about plants"
        payload = {
            "name": name,
            "description": description,
        }
        response = client_operator.post(
            "/api/app/services/wiki/tags/u",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            tag = await WikiTag.get(session, slug=slug)
            assert tag is not None
            assert tag.name == name
            assert tag.description == description

        # The new tag is now listed
        response = client_operator.get("/api/app/services/wiki/tags")
        assert name in [tag["name"] for tag in json.loads(response.text)]

        # Clean up test
        async with db.scoped_session() as session:
            await WikiTag.delete(session, slug=slug)

    async def test_create_failure_duplicate(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "pruning"
        # Setup test
        async with db.scoped_session() as session:
            await WikiTag.create(session, name=name)

        response = client_operator.post(
            "/api/app/services/wiki/tags/u",
            json={"name": name},
        )
        assert response.status_code == 422
        assert json.loads(response.text)["detail"] == (
            f"The wiki tag '{name}' already exists")

        # Clean up test
        async with db.scoped_session() as session:
            await WikiTag.delete(session, slug=slugify(name))

    async def test_update_failure_anon(self, client: TestClient):
        response = client.put("/api/app/services/wiki/tags/u/plants")
        assert response.status_code == 403

    async def test_update_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "watering"
        slug = slugify(name)
        # Setup test
        async with db.scoped_session() as session:
            await WikiTag.create(
                session, name=name, values={"description": "Old description"})

        description = "How to water plants"
        payload = {
            "description": description,
        }
        # The path uses the tag name (matched against `name`, not the slug)
        response = client_operator.put(
            f"/api/app/services/wiki/tags/u/{slug}",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            tag = await WikiTag.get(session, slug=slug)
            assert tag.description == description

        # Clean up test
        async with db.scoped_session() as session:
            await WikiTag.delete(session, slug=slug)


@pytest.mark.asyncio
class TestWikiArticles(ServicesEnabled, UsersAware, WikiAware):
    _services = [ServiceName.wiki]

    async def test_get_multiple(self, client: TestClient):
        response = client.get("/api/app/services/wiki/articles")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert len(data) == 1
        assert wiki_article_name in [article["name"] for article in data]

    async def test_create_failure_anon(self, client: TestClient):
        response = client.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/u")
        assert response.status_code == 403

    async def test_create_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        # Run test
        name = "New article name"
        slug = slugify(name)
        content = "New article content"
        payload = {
            "name": name,
            "content": content,
        }
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/u",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            article = await WikiArticle.get(
                session, topic_slug=wiki_topic_slug, slug=slug)
            assert article is not None
            assert article.name == name
            assert content == article.content

        # Clean up test
        async with db.scoped_session() as session:
            await WikiArticle.delete(
                session, topic_slug=wiki_topic_slug, slug=slug, author_id=operator.id)

    async def test_create_failure_payload(self, client_operator: TestClient):
        # No slug can be generated from the name
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/u",
            json={"name": "?!", "content": ""},
        )
        assert response.status_code == 422

    async def test_create_failure_duplicate(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/u",
            json={"name": wiki_article_name, "content": ""},
        )
        assert response.status_code == 422
        assert json.loads(response.text)["detail"] == (
            f"The wiki article '{wiki_article_name}' already exists in this topic")

    async def test_upload_failure_payload(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/u/upload_file",
            files={"file": ("article.md", b"\xff not utf-8")},
        )
        assert response.status_code == 422

    async def test_upload_failure_duplicate(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/u/upload_file",
            data={"name": wiki_article_name},
            files={"file": ("article.md", b"")},
        )
        assert response.status_code == 422
        assert json.loads(response.text)["detail"] == (
            f"The wiki article '{wiki_article_name}' already exists in this topic")

    async def test_update_upload_failure_payload(self, client_operator: TestClient):
        response = client_operator.put(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/upload_file",
            files={"file": ("article.md", b"\xff not utf-8")},
        )
        assert response.status_code == 422

    async def test_get(self, client: TestClient):
        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["topic"] == wiki_topic_name
        assert data["name"] == wiki_article_name
        assert data["content"] == wiki_article_content

    async def test_update_failure_anon(self, client: TestClient):
        response = client.put(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}")
        assert response.status_code == 403

    async def test_update_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper
    ):
        content = "Updated article content"
        payload = {
            "content": content,
        }
        # Run test
        response = client_operator.put(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            article = await WikiArticle.get(
                session, topic_slug=wiki_topic_slug, slug=wiki_article_slug)
            assert article is not None
            assert article.name == wiki_article_name
            assert content == article.content

        # Partly clean up test
        async with db.scoped_session() as session:
            await WikiArticle.update(
                session, topic_slug=wiki_topic_slug, slug=wiki_article_slug,
                author_id=operator.id, values={"version": 1})
            await WikiArticleVersion.delete_multiple(
                session, values=[{"id": 1}])

    async def test_delete_failure_anon(self, client: TestClient):
        response = client.delete(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}")
        assert response.status_code == 403

    async def test_delete_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        article_name = "To delete article"
        slug = slugify(article_name)
        # Setup test
        async with db.scoped_session() as session:
            await WikiArticle.create(
                session,
                topic_slug=wiki_topic_slug,
                name=article_name,
                author_id=operator.id,
                values={
                    "content": "",
                },
            )

        # Run test
        response = client_operator.delete(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/u/{slug}")
        assert response.status_code == 200

        async with db.scoped_session() as session:
            article = await WikiArticle.get(
                session, topic_slug=wiki_topic_slug, slug=slug)
            assert article is None

    async def test_get_history(self, client: TestClient, db: AsyncSQLAlchemyWrapper):
        lookup_keys = {"topic_slug": wiki_topic_slug, "slug": wiki_article_slug}
        # Update the article twice, first its content, then only its description
        async with db.scoped_session() as session:
            article = await WikiArticle.get(session, **lookup_keys)
            assert article is not None
            article_id = article.id
            first_version = article.version
            first_content = article.content
            first_description = article.description
            first_timestamp = article.timestamp

        second_content = "Second content"
        async with db.scoped_session() as session:
            await WikiArticle.update(
                session, author_id=admin.id, values={"content": second_content},
                **lookup_keys)
        async with db.scoped_session() as session:
            await WikiArticle.update(
                session, author_id=operator.id,
                values={"description": "A real description"}, **lookup_keys)

        # The article holds the last version ...
        async with db.scoped_session() as session:
            article = await WikiArticle.get(session, **lookup_keys)
            assert article is not None
            assert article.version == first_version + 2
            assert article.content == second_content
            assert article.description == "A real description"
            assert article.author_id == operator.id

            # ... and the history what each update replaced, not what it wrote
            second, first = await WikiArticleVersion.get_multiple(
                session, article_id=article_id, limit=2,
                order_by=WikiArticleVersion.version.desc())
            assert first.version == first_version
            assert first.content == first_content
            assert first.description == first_description
            assert first.author_id == operator.id
            assert first.timestamp == first_timestamp

            assert second.version == first_version + 1
            assert second.content == second_content
            assert second.description == first_description
            assert second.author_id == admin.id
            assert second.timestamp > first_timestamp

        # The route returns the past versions, the latest first
        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/history")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert [version["version"] for version in data[:2]] == [
            first_version + 1, first_version]
        assert [version["author_id"] for version in data[:2]] == [admin.id, operator.id]
        assert data[0]["topic"] == wiki_topic_name
        assert data[0]["article"] == wiki_article_name


@pytest.mark.asyncio
class TestWikiPictures(ServicesEnabled, UsersAware, WikiAware):
    _services = [ServiceName.wiki]

    async def test_create_failure_anon(self, client: TestClient):
        response = client.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/upload_file")
        assert response.status_code == 403

    async def test_create_failure_wrong_article(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/wrong_article/u/upload_file",
            data={"name": "Lost picture"},
            files={"file": ("picture.png", wiki_picture_content)},
        )
        assert response.status_code == 404

    async def test_create_failure_payload(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "Fake picture"
        # The extension is valid, but not the content
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/upload_file",
            data={"name": name},
            files={"file": ("picture.png", b"def not a true picture")},
        )
        assert response.status_code == 422

        async with db.scoped_session() as session:
            picture = await WikiPicture.get(
                session, topic_slug=wiki_topic_slug, article_slug=wiki_article_slug,
                slug=slugify(name))
            assert picture is None

    async def test_create_failure_too_many_pixels(self, client_operator: TestClient):
        # A tiny file, but whose header claims 100 000 x 100 000 pixels
        def chunk(kind: bytes, data: bytes) -> bytes:
            return (
                struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

        header = struct.pack(">IIBBBBB", 100_000, 100_000, 8, 2, 0, 0, 0)
        content = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", b"")
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/upload_file",
            data={"name": "Huge picture"},
            files={"file": ("picture.png", content)},
        )
        assert response.status_code == 422

    async def test_create_failure_duplicate(self, client_operator: TestClient):
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/upload_file",
            data={"name": wiki_picture_name},
            files={"file": ("picture.png", wiki_picture_content)},
        )
        assert response.status_code == 422
        assert json.loads(response.text)["detail"] == (
            f"The wiki picture '{wiki_picture_name}' already exists in this article")

    async def test_create_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "Cute plant picture"
        slug = slugify(name)
        # Run test
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/upload_file",
            data={"name": name},
            files={"file": ("picture.png", wiki_picture_content)},
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            picture = await WikiPicture.get(
                session, topic_slug=wiki_topic_slug, article_slug=wiki_article_slug,
                slug=slug)
            assert picture is not None
            assert picture.name == name

            # The picture is stored as webp, under the hash of the stored content
            stored = await picture.get_image()
            assert picture.extension == get_image_type(stored) == "webp"
            assert picture.hash == sha256(stored).hexdigest()
            # Lossless is the smallest for such a simple image
            assert np.array_equal(decode_image(stored), wiki_picture_array)

            # Clean up test
            await WikiPicture.delete(
                session, topic_slug=wiki_topic_slug, article_slug=wiki_article_slug,
                slug=slug, author_id=operator.id)

    async def test_get_multiple(self, client: TestClient):
        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/pictures")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert len(data) == 1
        assert data[0]["name"] == wiki_picture_name
        assert data[0]["article"] == wiki_article_name

    async def test_get(self, client: TestClient):
        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/{slugify(wiki_picture_name)}")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert data["topic"] == wiki_topic_name
        assert data["article"] == wiki_article_name
        assert data["name"] == wiki_picture_name

    async def test_delete_failure_anon(self, client: TestClient):
        response = client.delete(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/{slugify(wiki_picture_name)}")
        assert response.status_code == 403

    async def test_delete_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        picture_name = "to_delete_picture"
        # Setup test
        async with db.scoped_session() as session:
            await WikiPicture.create(
                session,
                topic_slug=wiki_topic_slug,
                article_slug=wiki_article_slug,
                name=picture_name,
                author_id= operator.id,
                values={"content": wiki_picture_content},
            )

        # Run test
        response = client_operator.delete(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/{slugify(picture_name)}")
        assert response.status_code == 200

        async with db.scoped_session() as session:
            picture = await WikiPicture.get(
                session, topic_slug=wiki_topic_slug, article_slug=wiki_article_slug,
                name=picture_name)
            assert picture is None

@pytest.mark.asyncio
class TestWikiNotFound(ServicesEnabled, UsersAware, WikiAware):
    _services = [ServiceName.wiki]

    async def test_get_failure_not_found(self, client: TestClient):
        wrong = "so wrong it doesn't match"

        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}")
        assert response.status_code == 200

        response = client.get(
            f"/api/app/services/wiki/topics/u/{slugify(wrong)}")
        assert response.status_code == 404

        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}")
        assert response.status_code == 200

        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{slugify(wrong)}")
        assert response.status_code == 404

        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u/{slugify(wiki_picture_name)}")
        assert response.status_code == 200

        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{slugify(wrong)}/u/{slugify(wiki_picture_name)}")
        assert response.status_code == 404
