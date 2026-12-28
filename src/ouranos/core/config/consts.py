from datetime import datetime, timezone
from enum import StrEnum


START_TIME = datetime.now(timezone.utc).replace(microsecond=0)


# Contracts
GAIA_CONTRACT = 2
REST_CONTRACT = 4
SOCKETIO_CONTRACT = 2

# Timeout
ECOSYSTEM_TIMEOUT = 60


# File size
MAX_TEXT_FILE_SIZE = 32 * 1024
MAX_PICTURE_FILE_SIZE = 10 * 1024 * 1024
MAX_PICTURE_SIZE = 1600

# File extensions
SUPPORTED_TEXT_EXTENSIONS = {"md", "txt"}
SUPPORTED_IMAGE_EXTENSIONS = {"gif", "jpeg", "jpg", "png", "webp"}

# Login
SESSION_FRESHNESS = 15 * 60
SESSION_TOKEN_VALIDITY = 31 * 24 * 60 * 60

REGISTRATION_TOKEN_VALIDITY = 24 * 60 * 60
PASSWORD_RESET_TOKEN_VALIDITY = 10 * 60


class TOKEN_SUBS(StrEnum):
    REGISTRATION = "registration"
    CONFIRMATION = "confirmation"
    RESET_PASSWORD = "reset_password"
    CAMERA_UPLOAD = "camera_upload"
    SESSION = "session"


class LOGIN_NAME(StrEnum):
    COOKIE = "session"
    HEADER = "Authorization"
