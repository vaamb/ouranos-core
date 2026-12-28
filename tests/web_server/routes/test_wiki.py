from fastapi.testclient import TestClient
import pytest

from sqlalchemy_wrapper import AsyncSQLAlchemyWrapper

from ouranos import json
from ouranos.core.database.models.app import (
    ServiceName, WikiArticle, WikiArticleVersion, WikiPicture, WikiTag, WikiTopic)
from ouranos.core.utils import slugify

from tests.data.app import (
    wiki_article_content, wiki_article_name, wiki_article_slug, wiki_picture_name, 
    wiki_topic_name, wiki_topic_slug)
from tests.data.auth import operator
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
        # Create a new version
        async with db.scoped_session() as session:
            await WikiArticle.update(
                session,
                topic_slug=wiki_topic_slug,
                slug=wiki_article_slug,
                author_id=operator.id,
                values={"description": "A real description"},
            )

            article = await WikiArticle.get(
                session, topic_slug=wiki_topic_slug, slug=wiki_article_slug)
            assert article is not None
            assert article.version == 2

        response = client.get(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/history")
        assert response.status_code == 200

        data = json.loads(response.text)
        assert len(data) == 1
        assert data[0]["topic"] == wiki_topic_name
        assert data[0]["article"] == wiki_article_name
        assert data[0]["version"] == 1
        assert data[0]["author_id"] == operator.id


@pytest.mark.asyncio
class TestWikiPictures(ServicesEnabled, UsersAware, WikiAware):
    _services = [ServiceName.wiki]

    async def test_create_failure_anon(self, client: TestClient):
        response = client.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u")
        assert response.status_code == 403

    async def test_create_failure_invalid_name(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "invalid.name"
        content = b"def not a true picture"
        payload = {
            "name": name,
            "extension": ".jpeg",
            "content": content.decode("utf-8"),
        }
        # Run test
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_name}/u",
            json=payload,
        )
        assert response.status_code == 404

    async def test_create_success(
            self,
            client_operator: TestClient,
            db: AsyncSQLAlchemyWrapper,
    ):
        name = "Cute plant picture"
        slug = slugify(name)
        content = b"def not a true picture"
        payload = {
            "name": name,
            "extension": ".jpeg",
            "content": content.decode("utf-8"),
        }
        # Run test
        response = client_operator.post(
            f"/api/app/services/wiki/topics/u/{wiki_topic_slug}/"
            f"u/{wiki_article_slug}/u",
            json=payload,
        )
        assert response.status_code == 200

        async with db.scoped_session() as session:
            picture = await WikiPicture.get(
                session, topic_slug=wiki_topic_slug, article_slug=wiki_article_slug,
                name=name)
            assert picture.name == name
            assert content == await picture.get_image()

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
                values={
                    "extension": ".png",
                    "content": b"",
                },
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
