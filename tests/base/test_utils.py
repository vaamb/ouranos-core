from datetime import datetime, timedelta, timezone
import struct
import time

import cv2
import numpy as np
import pytest

from ouranos.core.config.consts import MAX_PICTURE_SIZE
from ouranos.core.utils import (
    create_time_window, decode_image, downscale_image, encode_image, get_image_type)


class TestCreateTimeWindow:
    def test_aware_converted_to_utc(self):
        time_window = create_time_window(
            start_time=datetime(2026, 10, 20, 10, tzinfo=timezone(timedelta(hours=5, minutes=30))),
            end_time=datetime(2026, 10, 20, 12, tzinfo=timezone.utc),
            grace_time=0,
        )
        assert time_window.start == datetime(2026, 10, 20, 4, 30, tzinfo=timezone.utc)
        assert time_window.end == datetime(2026, 10, 20, 12, tzinfo=timezone.utc)

    def test_naive_is_local(self, monkeypatch: pytest.MonkeyPatch):
        # Naive datetimes only come from `datetime.now()`, so they are local
        monkeypatch.setenv("TZ", "Asia/Kolkata")  # UTC+05:30, no DST
        time.tzset()
        try:
            time_window = create_time_window(
                start_time=datetime(2026, 10, 20, 10),
                end_time=datetime(2026, 10, 20, 12, tzinfo=timezone.utc),
                grace_time=0,
            )
        finally:
            monkeypatch.undo()
            time.tzset()
        assert time_window.start == datetime(2026, 10, 20, 4, 30, tzinfo=timezone.utc)

    def test_mixed_naive_and_aware(self):
        # Used to raise a `TypeError` when subtracting naive from aware
        time_window = create_time_window(
            start_time=datetime.now() - timedelta(days=1),
            end_time=datetime.now(timezone.utc),
        )
        assert time_window.start.tzinfo is timezone.utc
        assert time_window.end.tzinfo is timezone.utc

    def test_failure_max_window_length(self):
        with pytest.raises(ValueError):
            create_time_window(
                start_time=datetime(2026, 10, 1, tzinfo=timezone.utc),
                end_time=datetime(2026, 10, 20, tzinfo=timezone.utc),
                max_window_length=7,
            )


def create_diagram(height: int = 60, width: int = 80) -> np.ndarray:
    """Flat colours: smaller in lossless webp"""
    array = np.full((height, width, 3), 255, dtype=np.uint8)
    array[height // 4:height // 2, width // 4:width // 2] = (0, 128, 0)
    return array


def create_noise(height: int = 60, width: int = 80) -> np.ndarray:
    """Random pixels, like a very detailed photo: smaller in lossy webp"""
    rng = np.random.default_rng(seed=42)
    return rng.integers(0, 256, (height, width, 3), dtype=np.uint8)


def encode(array: np.ndarray, extension: str) -> bytes:
    ok, buffer = cv2.imencode(extension, array)
    assert ok
    return buffer.tobytes()


def add_exif_rotation(jpeg: bytes) -> bytes:
    """Add an exif orientation of 6: to be rotated by 90 degrees clockwise"""
    # Tiff header, then a single entry: tag 0x0112 (orientation), of type short
    tiff = (
        b"MM\x00*" + struct.pack(">IH", 8, 1)
        + struct.pack(">HHIHH", 0x0112, 3, 1, 6, 0)
        + struct.pack(">I", 0)
    )
    exif = b"Exif\x00\x00" + tiff
    # The exif segment comes right after the 2 bytes marking the start of the image
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + jpeg[2:]


class TestGetImageType:
    @pytest.mark.parametrize("extension, image_type", [
        (".jpg", "jpeg"), (".png", "png"), (".webp", "webp"), (".gif", "gif"),
    ])
    def test_supported(self, extension: str, image_type: str):
        assert get_image_type(encode(create_diagram(), extension)) == image_type

    @pytest.mark.parametrize("content", [
        b"",
        b"def not a true picture",
        b"RIFF\x00\x00\x00\x00WAVE",  # Same container as webp, but it is a sound
        encode(create_diagram(), ".bmp"),
    ])
    def test_unsupported(self, content: bytes):
        assert get_image_type(content) is None


class TestDecodeImage:
    def test_keep_alpha(self):
        alpha = np.full((60, 80), 100, dtype=np.uint8)
        array = np.dstack([create_diagram(), alpha])
        assert np.array_equal(decode_image(encode(array, ".png")), array)

    def test_apply_exif_rotation(self):
        jpeg = encode(create_diagram(height=60, width=80), ".jpg")
        rotated = decode_image(add_exif_rotation(jpeg))
        assert rotated.shape == (80, 60, 3)
        assert np.array_equal(
            rotated, cv2.rotate(decode_image(jpeg), cv2.ROTATE_90_CLOCKWISE))

    def test_convert_16_bits(self):
        array = create_noise()
        decoded = decode_image(encode(array.astype(np.uint16) * 257, ".png"))
        assert decoded.dtype == np.uint8
        assert np.array_equal(decoded, array)

    def test_failure_invalid_content(self):
        with pytest.raises(ValueError, match="Invalid image"):
            decode_image(b"def not a true picture")

    def test_failure_truncated(self):
        content = encode(create_noise(), ".jpg")
        with pytest.raises(ValueError, match="Invalid image"):
            decode_image(content[:len(content) // 2])


class TestDownscaleImage:
    @pytest.mark.parametrize("shape, expected", [
        ((300, 400), (75, 100)),  # Landscape
        ((400, 300), (100, 75)),  # Portrait
        ((1, 1000), (1, 100)),  # Very thin: keep at least 1 px
    ])
    def test_keep_proportions(self, shape: tuple[int, int], expected: tuple[int, int]):
        array = np.zeros((*shape, 3), dtype=np.uint8)
        assert downscale_image(array, max_size=100).shape == (*expected, 3)

    @pytest.mark.parametrize("channels", [(), (3,), (4,)])
    def test_keep_channels(self, channels: tuple[int, ...]):
        array = np.zeros((300, 400, *channels), dtype=np.uint8)
        assert downscale_image(array, max_size=100).shape == (75, 100, *channels)

    def test_never_upscale(self):
        array = create_noise(height=60, width=80)
        assert np.array_equal(downscale_image(array, max_size=80), array)
        assert np.array_equal(downscale_image(array, max_size=100), array)

    def test_default_size(self):
        array = np.zeros((10, MAX_PICTURE_SIZE * 2, 3), dtype=np.uint8)
        assert downscale_image(array).shape == (5, MAX_PICTURE_SIZE, 3)


class TestEncodeImage:
    @pytest.mark.parametrize("image_type", ["jpeg", "png", "webp", "gif"])
    def test_always_webp(self, image_type):
        array = create_diagram()
        content, new_type = encode_image(array, image_type)
        assert new_type == get_image_type(content) == "webp"
        assert decode_image(content).shape == array.shape

    def test_png_diagram_is_lossless(self):
        array = create_diagram()
        content, _ = encode_image(array, "png")
        assert np.array_equal(decode_image(content), array)

    def test_png_photo_is_lossy(self):
        # Lossless would be bigger, so the result is the same as for a jpeg
        array = create_noise()
        content, _ = encode_image(array, "png")
        assert content == encode_image(array, "jpeg")[0]
        assert not np.array_equal(decode_image(content), array)

    def test_keep_alpha(self):
        alpha = np.full((60, 80), 100, dtype=np.uint8)
        array = np.dstack([create_diagram(), alpha])
        for image_type in ("png", "webp"):
            content, _ = encode_image(array, image_type)
            assert np.array_equal(decode_image(content)[..., 3], alpha)
