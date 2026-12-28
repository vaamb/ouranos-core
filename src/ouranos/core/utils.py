from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json as _json
import re
import typing as t
from typing import Any, Literal, Protocol
import warnings

import cv2
import jwt
import numpy as np
import orjson
from sqlalchemy import Row
from slugify import slugify as _slugify

from ouranos.core.config.base import BaseConfigDict
from ouranos.core.config import consts
from ouranos.core.exceptions import (
    ExpiredTokenError, InvalidTokenError, TokenError)
from ouranos.core.database.models.utils import TimeWindow


class Stringable(Protocol):
    def __str__(self) -> str: ...


def _serializer(o: Any) -> dict | str:
    if isinstance(o, Row):
        return o.tuple()  # return a tuple
    #    return {**o._mapping}  # return a dict
    if hasattr(o, "__html__"):
        return str(o.__html__())
    return _json.JSONEncoder().default(o)


class SingletonMeta(type):
    _instances: dict[str, Any] = {}

    def __call__(cls, *args, **kwargs):
        try:
            return cls._instances[cls.__name__]
        except KeyError:
            instance = super().__call__(*args, **kwargs)
            cls._instances[cls.__name__] = instance
            return instance

    @classmethod
    def detach_instance(cls, cls_name: str) -> None:
        del cls._instances[cls_name]


class json:
    @staticmethod
    def dumps(obj) -> bytes:
        return orjson.dumps(obj, default=_serializer)

    @staticmethod
    def loads(obj) -> t.Any:
        return orjson.loads(obj)


def create_time_window(
        start_time: str | datetime | None = None,
        end_time: str | datetime | None = None,
        window_length: int | None = 7,
        rounding_base: int = 10,
        grace_time: int = 60,
        max_window_length: int | None = 7,
) -> TimeWindow:
    def extract_dt(dt: str | datetime, limit_name: str) -> datetime:
        if isinstance(dt, str):
            return datetime.fromisoformat(dt).astimezone(timezone.utc)
        elif isinstance(dt, datetime):
            return dt.astimezone(timezone.utc)
        else:
            raise ValueError(f"'{limit_name}' is not a valid ISO (8601) time.")
    # Get end time
    if end_time:
        end = extract_dt(end_time, "end_time")
    else:
        end = datetime.now(timezone.utc)
    # Get or deduce start time
    if start_time:
        start = extract_dt(start_time, "start_time")
        if max_window_length and end - start > timedelta(days=max_window_length):
            raise ValueError(f"Max time window length is {max_window_length} days.")
    else:
        if window_length is None:
            raise ValueError(
                "Cannot create a time window without a start time or a window "
                "length."
            )
        start = end - timedelta(days=window_length)
    if start > end:
        start, end = end, start
    return TimeWindow(
        start=round_datetime(start, rounding_base, 0),
        end=round_datetime(end, rounding_base, grace_time),
    )


def round_datetime(
        dt: datetime,
        rounding_base: int = 10,
        grace_time: int = 60
) -> datetime:
    """ Round `dt` to the nearest `rounding_base` minutes to ease result caching
    """
    grace_timedelta = timedelta(seconds=grace_time)
    rounded_minute = dt.minute // rounding_base * rounding_base
    return (
        dt.replace(minute=rounded_minute, second=0, microsecond=0) + grace_timedelta
    )


def humanize_list(lst: list) -> str:
    list_length = len(lst)
    if list_length == 0:
        return ""
    elif list_length == 1:
        return lst[0]
    else:
        return f"{', '.join(lst[:list_length-1])} and {lst[list_length-1]}"


class Tokenizer:
    algorithm = "HS256"

    @staticmethod
    def dumps(payload: dict, secret_key: str | None = None) -> str:
        from ouranos import current_app
        secret_key = secret_key or current_app.config["SECRET_KEY"]
        if not secret_key:
            raise RuntimeError(
                "Either provide a `secret_key` or setup `Tokenizer.secret_key`"
            )
        elif (
            not any((current_app.config["DEVELOPMENT"], current_app.config["TESTING"]))
            and secret_key == "secret_key"
        ):
            raise RuntimeError(
                "You need to set the environment variable 'SECRET_KEY' when "
                "using Ouranos in a production environment."
            )
        return jwt.encode(payload, secret_key, algorithm=Tokenizer.algorithm)

    @staticmethod
    def loads(token: str, secret_key: str | None = None) -> dict:
        from ouranos import current_app
        secret_key = secret_key or current_app.config["SECRET_KEY"]
        if not secret_key:
            raise RuntimeError(
                "Either provide a `secret_key` or setup `Tokenizer.secret_key`"
            )
        elif (
            not any((current_app.config["DEVELOPMENT"], current_app.config["TESTING"]))
            and secret_key == "secret_key"
        ):
            raise RuntimeError(
                "You need to set the environment variable 'SECRET_KEY' when "
                "using Ouranos in a production environment."
            )
        try:
            return jwt.decode(token, secret_key, algorithms=[Tokenizer.algorithm])
        except jwt.ExpiredSignatureError:
            raise ExpiredTokenError
        except jwt.InvalidTokenError:
            raise InvalidTokenError
        except jwt.PyJWTError:
            raise TokenError

    @staticmethod
    def create_token(
            subject: str,
            expiration_delay: int | None = 60 * 60 * 24,
            other_claims: dict | None = None,
    ) -> str:
        payload: dict[str, Any] = {"sub": subject}
        if expiration_delay is not None:
            exp = datetime.now(timezone.utc) + timedelta(seconds=expiration_delay)
            payload["exp"] = exp
        other_claims = other_claims or {}
        for key, value in other_claims.items():
            if value is not None:
                payload[key] = value
        return Tokenizer.dumps(payload)


def stripped_warning(msg):
    def custom_format_warning(
            message: Warning | str,
            category: type[Warning],
            filename: str,
            lineno: int,
            line: str | None = None,
    ) -> str:
        return str(message) + '\n'

    format_warning = warnings.formatwarning
    warnings.formatwarning = custom_format_warning  # ty: ignore[invalid-assignment]
    warnings.warn(msg)
    warnings.formatwarning = format_warning


def check_secret_key(config: BaseConfigDict) -> str | None:
    if any((config["DEVELOPMENT"], config["TESTING"])):
        return (
            "You are currently running Ouranos in development and/or testing mode"
        )
    else:
        for secret in ("SECRET_KEY", "CONNECTION_KEY"):
            if config.get(secret) == "secret_key":
                raise RuntimeError(
                    f"You need to set the environment variable '{secret}' when "
                    f"using Ouranos in a production environment."
                )


def slugify(s: Stringable) -> str:
    return _slugify(str(s), separator="_", lowercase=True)


def check_filename(full_filename: str | None, extensions: set[str]) -> None:
    if full_filename is None:
        raise ValueError("The full filename with extension should be provided")
    split = full_filename.split(".")
    if len(split) != 2:
        if len(split) < 2:
            raise ValueError("The full filename with extension should be provided")
        raise ValueError("Files cannot contain '.' in their name")
    name, extension = split
    if extension.lower() not in extensions:
        raise ValueError(
            f"This file extension is not supported. Extensions supported: "
            f"{humanize_list([*extensions])}"
        )


def parse_str_value(value: str) -> int | float | bool | str:
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    return value


def parse_config_override(config_override: list[str]) -> dict[str, Any]:
    config_override_dict: dict[str, Any] = {}
    for overridden in config_override:
        if "=" not in overridden:
            raise ValueError(f"Invalid format '{overridden}'. Expected key=value")
        key, value = overridden.split("=", maxsplit=1)
        config_override_dict[key.strip()] = parse_str_value(value.strip())
    return config_override_dict


def utc_now_second() -> datetime:
    return datetime.now(tz=timezone.utc).replace(microsecond=0)


def validate_uid(uid: str, length: int = 16) -> None:
    regex = r"^[a-zA-Z][0-9a-zA-Z]{" + str(length-1) + "}$"
    if re.match(regex, uid) is None:
        raise ValueError("Wrong uid format.")


def format_error(e: BaseException) -> str:
    return f"Error msg: `{e.__class__.__name__}: {e}`."


ImageType = Literal["jpeg", "png", "webp", "gif"]


def get_image_type(content: bytes) -> ImageType | None:
    if content.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    return None


# Together, these flags should keep the alpha channel and apply the exif rotation to
#  the image
_IMAGE_FLAGS = cv2.IMREAD_COLOR | cv2.IMREAD_ANYCOLOR | cv2.IMREAD_ANYDEPTH

def decode_image(content: bytes, flags = _IMAGE_FLAGS) -> np.ndarray:
    try:
        array = cv2.imdecode(np.frombuffer(content, np.uint8), flags)
    except cv2.error:  # Raised when the header claims too many pixels, for ex.
        raise ValueError("Invalid image")
    if array is None:
        raise ValueError("Invalid image")
    if array.dtype == np.uint16:  # 16-bit PNG, WebP only supports 8 bits
        array = cv2.convertScaleAbs(array, alpha=1 / 257)
    return array


def downscale_image(array: np.ndarray, max_size: int = consts.MAX_PICTURE_SIZE) -> np.ndarray:
    height, width = array.shape[:2]
    ratio = max_size / max(height, width)
    if ratio >= 1:  # Never upscale
        return array
    new_size = (max(1, round(width * ratio)), max(1, round(height * ratio)))
    return cv2.resize(array, new_size, interpolation=cv2.INTER_AREA)


def _encode_webp(array: np.ndarray, quality: int) -> bytes:
    # If quality is > 100, opencv will use lossless webp. It can be smaller for
    # diagrams but bigger for photos (similarly as png)
    ok, buffer = cv2.imencode(".webp", array, [cv2.IMWRITE_WEBP_QUALITY, quality])
    if not ok:
        raise ValueError("Could not encode the image")
    return buffer.tobytes()


def encode_image(array: np.ndarray, image_type: ImageType) -> tuple[bytes, ImageType]:
    content = _encode_webp(array, 80)
    if image_type == "png":
        lossless_content = _encode_webp(array, 101)
        content = min(content, lossless_content, key=len)
    return content, "webp"
