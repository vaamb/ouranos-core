from __future__ import annotations

from typing import Annotated

from fastapi import (
    APIRouter, Body, Depends, Form, HTTPException, Query, Path, status, UploadFile)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ouranos.core.config.consts import (
    MAX_PICTURE_FILE_SIZE, MAX_TEXT_FILE_SIZE, SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_TEXT_EXTENSIONS)
from ouranos.core.database.models.app import (
    ServiceName, UserMixin, WikiArticleNotFound, WikiArticle, WikiArticleVersion,
    WikiPicture, WikiTag, WikiTopic)
from ouranos.core.utils import check_filename, humanize_list, slugify
from ouranos.web_server.auth import get_current_user, is_operator
from ouranos.web_server.dependencies import get_session
from ouranos.web_server.routes.services.utils import service_enabled
from ouranos.web_server.validate.wiki import (
    WikiArticleContent,  WikiArticleInfo, WikiArticleVersionInfo,
    WikiArticleCreationPayload, WikiArticleUpdatePayload,
    WikiArticlePictureInfo,
    WikiTagCreationPayload, WikiTagInfo, WikiTagUpdatePayload,
    WikiTopicCreationPayload, WikiTopicInfo, WikiTopicTemplatePayload,
    WikiTopicUpdatePayload)


router = APIRouter(
    prefix="/wiki",
    responses={
        204: {"description": "Empty result"},
        404: {"description": "Not found"},
    },
    dependencies=[Depends(service_enabled(ServiceName.wiki))],
    tags=["app/services/wiki"],
)


topic_slug_annotation = Annotated[str, Path(description="The slug of the topic")]
article_slug_annotation = Annotated[str, Path(description="The slug of the article")]
picture_slug_annotation = Annotated[str, Path(description="The slug of the picture")]

async def topic_or_abort(
        session: AsyncSession,
        slug: str,
) -> WikiTopic:
    topic = await WikiTopic.get(session, slug=slug)
    if not topic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No topic(s) found"
        )
    return topic


async def article_or_abort(
        session: AsyncSession,
        topic_slug: str,
        slug: str,
) -> WikiArticle:
    article = await WikiArticle.get(session, topic_slug=topic_slug, slug=slug)
    if not article:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No article(s) found"
        )
    return article


def check_name_or_abort(name: str) -> None:
    # The slug identifying the object is generated from its name
    if not slugify(name):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The name must contain at least one letter or digit"
        )


async def read_text_or_abort(file: UploadFile) -> str:
    content = await file.read()
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The file must be encoded in UTF-8"
        )


@router.get("/tags",
            response_model=list[WikiTagInfo])
async def get_tags(
        *,
        limit: Annotated[
            int,
            Query(description="The number of tags name to fetch")
        ] = 100,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    if limit > 100:
        limit = 100
    tags = await WikiTag.get_multiple(session, limit=limit)
    return tags


@router.post("/tags/u",
             dependencies=[Depends(is_operator)])
async def create_tag(
        payload: Annotated[
            WikiTagCreationPayload,
            Body(description="The new tag information"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    wiki_tag_dict = payload.model_dump()
    name = wiki_tag_dict.pop("name")
    try:
        await WikiTag.create(
            session,
            name=name,
            values=wiki_tag_dict,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The wiki tag '{name}' already exists"
        )
    return f"A new wiki tag '{payload.name}' was successfully created.",


@router.put("/tags/u/{tag_slug}",
            dependencies=[Depends(is_operator)])
async def update_tag(
        tag_slug: Annotated[str, Path(description="The name of the tag")],
        payload: Annotated[
            WikiTagUpdatePayload,
            Body(description="The tag updated information"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    tag = await WikiTag.get(session, slug=tag_slug)
    if not tag:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No topic(s) found"
        )
    wiki_tag_dict = payload.model_dump(exclude_defaults=True)
    await WikiTag.update(
        session,
        slug=tag_slug,
        values=wiki_tag_dict,
    )
    return f"Wiki tag '{tag_slug}' was successfully updated."


@router.get("/topics",
            response_model=list[WikiTopicInfo])
async def get_topics(
        *,
        tags: Annotated[
            list[str] | None,
            Query(description="The tags of the topics"),
        ] = None,
        limit: Annotated[
            int,
            Query(description="The number of topics name to fetch")
        ] = 50,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    if limit > 50:
        limit = 50
    topics = await WikiTopic.get_multiple(session, tags_name=tags, limit=limit)
    return topics


@router.post("/topics/u",
             dependencies=[Depends(is_operator)])
async def create_topic(
        payload: Annotated[
            WikiTopicCreationPayload,
            Body(description="The new topic information"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    wiki_topic_dict = payload.model_dump(by_alias=True)
    name = wiki_topic_dict.pop("name")
    check_name_or_abort(name)
    try:
        await WikiTopic.create(
            session,
            name=name,
            values=wiki_topic_dict,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The wiki topic '{name}' already exists"
        )
    return f"A new wiki topic '{payload.name}' was successfully created."


@router.get("/topics/u/{topic_slug}",
            response_model=WikiTopicInfo)
async def get_topic(
        *,
        topic_slug: topic_slug_annotation,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    topic = await topic_or_abort(session, slug=topic_slug)
    return topic


@router.put("/topics/u/{topic_slug}",
               dependencies=[Depends(is_operator)])
async def update_topic(
        topic_slug: topic_slug_annotation,
        payload: Annotated[
            WikiTopicUpdatePayload,
            Body(description="The topic updated information"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    await topic_or_abort(session, slug=topic_slug)
    wiki_topic_dict = payload.model_dump(by_alias=True, exclude_defaults=True)
    await WikiTopic.update(
        session,
        slug=topic_slug,
        values=wiki_topic_dict,
    )
    return f"Wiki topic '{topic_slug}' was successfully updated.",


@router.delete("/topics/u/{topic_slug}",
               dependencies=[Depends(is_operator)])
async def delete_topic(
        topic_slug: topic_slug_annotation,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    await topic_or_abort(session, slug=topic_slug)
    await WikiTopic.delete(session, slug=topic_slug)
    return f"Wiki topic '{topic_slug}' was successfully deleted.",


@router.get("/topics/u/{topic_slug}/articles",
            response_model=list[WikiArticleInfo])
async def get_topic_articles(
        *,
        topic_slug: topic_slug_annotation,
        tags: Annotated[
            list[str] | None,
            Query(description="The tags of the articles"),
        ] = None,
        limit: Annotated[
            int,
            Query(description="The number of articles name to fetch")
        ] = 50,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    if limit > 50:
        limit = 50
    await topic_or_abort(session, slug=topic_slug)
    articles = await WikiArticle.get_multiple(
        session, topic_slug=topic_slug, tags_name=tags, limit=limit)  # ty: ignore[invalid-argument-type]
    return articles


@router.get("/topics/u/{topic_slug}/template",
            response_model=str)
async def get_topic_template(
        topic_slug: topic_slug_annotation,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    topic = await topic_or_abort(session, slug=topic_slug)
    try:
        template = await topic.get_template()
        return template
    except WikiArticleNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND)


@router.post("/topics/u/{topic_slug}/template",
             dependencies=[Depends(is_operator)])
async def create_topic_template(
        topic_slug: topic_slug_annotation,
        payload: Annotated[
            WikiTopicTemplatePayload,
            Body(description="The new topic template"),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    topic = await topic_or_abort(session, slug=topic_slug)
    await topic.create_template(session, template=payload.content)
    return f"A new template for topic '{topic_slug}' was created"


@router.post("/topics/u/{topic_slug}/template/upload_file",
             dependencies=[Depends(is_operator)])
async def upload_topic_template(
        topic_slug: topic_slug_annotation,
        file: UploadFile,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    if not file.filename or not file.filename.endswith(".md"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="File should be a valid '.md' file"
        )
    topic = await topic_or_abort(session, slug=topic_slug)
    content = await read_text_or_abort(file)
    await topic.create_template(session, template=content)
    return f"A new template for topic '{topic_slug}' was created"


@router.post("/topics/u/{topic_slug}/u",
             dependencies=[Depends(is_operator)])
async def create_article(
        topic_slug: topic_slug_annotation,
        payload: Annotated[
            WikiArticleCreationPayload,
            Body(description="The new article"),
        ],
        current_user: Annotated[UserMixin, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    await topic_or_abort(session, slug=topic_slug)
    wiki_article_dict = payload.model_dump(by_alias=True)
    name = wiki_article_dict.pop("name")
    check_name_or_abort(name)
    try:
        await WikiArticle.create(
            session,
            topic_slug=topic_slug,
            name=name,
            author_id= current_user.id,
            values=wiki_article_dict,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The wiki article '{name}' already exists in this topic"
        )
    return "A new wiki article was successfully created."


@router.post("/topics/u/{topic_slug}/u/upload_file",
             dependencies=[Depends(is_operator)])
async def upload_article(
        *,
        topic_slug: topic_slug_annotation,
        name: Annotated[str | None, Form()] = None,
        description: Annotated[str | None, Form()] = None,
        tags: Annotated[list[str] | None, Form()] = None,
        file: UploadFile,
        current_user: Annotated[UserMixin, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    try:
        check_filename(file.filename, SUPPORTED_TEXT_EXTENSIONS)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{e}"
        )
    assert file.filename is not None
    await topic_or_abort(session, slug=topic_slug)
    if (file.size or 0) > MAX_TEXT_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File too large"
        )
    content = await read_text_or_abort(file)
    name = name or file.filename.split(".")[0]
    check_name_or_abort(name)
    try:
        await WikiArticle.create(
            session,
            topic_slug=topic_slug,
            name=name,
            author_id=current_user.id,
            values={
                "description": description,
                "tags_name": tags,
                "content": content,
            },
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The wiki article '{name}' already exists in this topic"
        )
    return "A new wiki article was successfully uploaded."


@router.get("/topics/u/{topic_slug}/u/{article_slug}",
            response_model=WikiArticleContent)
async def get_article(
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    article = await article_or_abort(session, topic_slug=topic_slug, slug=article_slug)
    return article


@router.put("/topics/u/{topic_slug}/u/{article_slug}",
            dependencies=[Depends(is_operator)])
async def update_article(
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        payload: Annotated[
            WikiArticleUpdatePayload,
            Body(description="The article updated information")
        ],
        current_user: Annotated[UserMixin, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    await article_or_abort(session, topic_slug=topic_slug, slug=article_slug)
    wiki_article_dict = payload.model_dump(by_alias=True, exclude_defaults=True)
    await WikiArticle.update(
        session,
        topic_slug=topic_slug,
        slug=article_slug,
        author_id=current_user.id,
        values=wiki_article_dict,
    )
    return f"Wiki article '{article_slug}' was successfully updated."


@router.delete("/topics/u/{topic_slug}/u/{article_slug}",
               dependencies=[Depends(is_operator)])
async def delete_article(
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        current_user: Annotated[UserMixin, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    await article_or_abort(session, topic_slug=topic_slug, slug=article_slug)
    await WikiArticle.delete(
        session, topic_slug=topic_slug, slug=article_slug,
        author_id=current_user.id)
    return f"Wiki article '{article_slug}' was successfully deleted."


@router.put("/topics/u/{topic_slug}/u/{article_slug}/upload_file",
            dependencies=[Depends(is_operator)])
async def update_article_upload(
        *,
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        description: Annotated[str | None, Form()] = None,
        tags: Annotated[list[str] | None, Form()] = None,
        file: UploadFile,
        current_user: Annotated[UserMixin, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    try:
        check_filename(file.filename, SUPPORTED_TEXT_EXTENSIONS)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{e}"
        )
    await article_or_abort(session, topic_slug=topic_slug, slug=article_slug)
    if (file.size or 0) > MAX_TEXT_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File too large"
        )
    content = await read_text_or_abort(file)
    await WikiArticle.update(
        session,
        topic_slug=topic_slug,
        slug=article_slug,
        author_id=current_user.id,
        values={
            "description": description,
            "tags_name": tags,
            "content": content,
        },
    )
    return "A new wiki article was successfully uploaded."


@router.get("/topics/u/{topic_slug}/u/{article_slug}/history",
            response_model=list[WikiArticleVersionInfo])
async def get_article_history(
        *,
        topic_slug: Annotated[str, Path(description="The name of the topic")],
        article_slug: Annotated[str, Path(description="The name of the article")],
        limit: Annotated[
            int,
            Query(description="The number of topics name to fetch", le=10)
        ] = 3,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    article = await article_or_abort(session, topic_slug=topic_slug, slug=article_slug)
    history = await WikiArticleVersion.get_multiple(
        session, article_id=article.id, limit=limit,
        order_by=WikiArticleVersion.version.desc())
    return history


@router.get("/topics/u/{topic_slug}/u/{article_slug}/pictures",
            response_model=list[WikiArticlePictureInfo])
async def get_article_pictures(
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    await article_or_abort(session, topic_slug=topic_slug, slug=article_slug)
    pictures = await WikiPicture.get_multiple(
        session, topic_slug=topic_slug, article_slug=article_slug)
    return pictures


@router.post("/topics/u/{topic_slug}/u/{article_slug}/u/upload_file",
             dependencies=[Depends(is_operator)])
async def upload_picture(
        *,
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        name: Annotated[str, Form()],
        description: Annotated[str | None, Form()] = None,
        tags: Annotated[list[str] | None, Form()] = None,
        file: UploadFile,
        current_user: Annotated[UserMixin, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    try:
        check_filename(file.filename, SUPPORTED_IMAGE_EXTENSIONS)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{e}"
        )
    assert file.filename is not None
    if (file.size or 0) > MAX_PICTURE_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Picture too large"
        )
    article = await article_or_abort(session, topic_slug=topic_slug, slug=article_slug)
    name = name or file.filename.split(".")[0]
    check_name_or_abort(name)
    try:
        await WikiPicture.create(
            session,
            article_id=article.id,
            name=name,
            author_id=current_user.id,
            values={
                "description": description,
                "tags_name": tags,
                "content": await file.read(),
            },
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Invalid picture. Types supported: "
                f"{humanize_list([*SUPPORTED_IMAGE_EXTENSIONS])}"
            )
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The wiki picture '{name}' already exists in this article"
        )
    return "A new wiki picture was successfully uploaded."


@router.get("/topics/u/{topic_slug}/u/{article_slug}/u/{picture_slug}",
            response_model=WikiArticlePictureInfo)
async def get_picture(
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        picture_slug: picture_slug_annotation,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    picture = await WikiPicture.get(
        session, topic_slug=topic_slug, article_slug=article_slug, slug=picture_slug)
    if not picture:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No picture found"
        )
    return picture


@router.delete("/topics/u/{topic_slug}/u/{article_slug}/u/{picture_slug}",
               dependencies=[Depends(is_operator)])
async def delete_picture(
        topic_slug: topic_slug_annotation,
        article_slug: article_slug_annotation,
        picture_slug: picture_slug_annotation,
        current_user: Annotated[UserMixin, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
):
    picture = await WikiPicture.get(
        session, topic_slug=topic_slug, article_slug=article_slug,
        slug=picture_slug)
    if not picture:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No picture(s) found"
        )
    await WikiPicture.delete(
        session, article_id=picture.article_id, slug=picture_slug,
        author_id=current_user.id)
    return f"The wiki picture '{picture_slug}' was successfully deleted."


@router.get("/articles",
            response_model=list[WikiArticleInfo])
async def get_articles(
        *,
        topic_slug: Annotated[
            list[str] | None,
            Query(description="The slug of the topics"),
        ] = None,
        article_slug: Annotated[
              list[str] | None,
              Query(description="The slug of the articles"),
        ] = None,
        tags: Annotated[
            list[str] | None,
            Query(description="The tags of the articles"),
        ] = None,
        limit: Annotated[
            int,
            Query(description="The number of topics name to fetch", le=50)
        ] = 10,
        session: Annotated[AsyncSession, Depends(get_session)],
):
    articles = await WikiArticle.get_multiple(
        session, topic_slug=topic_slug, slug=article_slug, tags_name=tags, limit=limit)  # ty: ignore[invalid-argument-type]
    return articles
