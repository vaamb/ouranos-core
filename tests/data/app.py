from datetime import datetime, timedelta, timezone

import cv2
import gaia_validators as gv
import numpy as np

from ouranos.core.database.models.app import CalendarEventVisibility
from ouranos.core.utils import slugify

timestamp_now = datetime.now(timezone.utc)


calendar_event_users = {
    "level": gv.WarningLevel.low,
    "visibility": CalendarEventVisibility.users,
    "title": "A users event",
    "description": "That is not really important",
    "start_time": timestamp_now + timedelta(days=2),
    "end_time": timestamp_now + timedelta(days=5),
}

calendar_event_public = {
    "level": gv.WarningLevel.low,
    "visibility": CalendarEventVisibility.public,
    "title": "A public event",
    "description": "That is not really important",
    "start_time": timestamp_now + timedelta(days=1),
    "end_time": timestamp_now + timedelta(days=5),
}


calendar_event_private = {
    "level": gv.WarningLevel.low,
    "visibility": CalendarEventVisibility.private,
    "title": "A private event",
    "description": "That not really important",
    "start_time": timestamp_now + timedelta(days=3),
    "end_time": timestamp_now + timedelta(days=5),
}


wiki_topic_name = "Topic"
wiki_topic_slug = slugify(wiki_topic_name)
wiki_article_name = "Article"
wiki_article_slug = slugify(wiki_article_name)
wiki_article_content = "Content"
wiki_picture_name = "Picture"
# A small synthetic image: a green square on a white background
wiki_picture_array = np.full((30, 40, 3), 255, dtype=np.uint8)
wiki_picture_array[10:20, 10:20] = (0, 128, 0)
wiki_picture_content: bytes = cv2.imencode(".png", wiki_picture_array)[1].tobytes()
