"""Turn Discord images into Responses API image inputs. Bytes never go to SQLite."""

import base64
import io
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 8 * 1024 * 1024
_FETCH_TIMEOUT_SECONDS = 10.0

_EXT_KIND = {
    "png": "png",
    "jpg": "jpeg",
    "jpeg": "jpeg",
    "webp": "webp",
    "gif": "gif",
}
_MIME_KIND = {
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/webp": "webp",
    "image/gif": "gif",
}
_KIND_MIME = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}


class ImageSkip(Exception):
    """One attachment could not be used. The caller keeps going."""


@dataclass(frozen=True)
class ImageCandidate:
    filename: str
    content_type: str | None
    data: bytes


@dataclass(frozen=True)
class ImageBatch:
    data_urls: list[str]
    accepted: int
    unreadable: int
    skipped_non_image: int
    truncated: bool
    source: str = ""

    @property
    def placeholder(self) -> str:
        if self.accepted <= 0:
            return ""
        return f"[画像{self.accepted}枚]"


def worth_reading(filename: str, content_type: str | None) -> bool:
    """Download when it might be an image. Sniff the bytes afterwards."""
    if image_kind(filename, content_type):
        return True
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime in {"", "application/octet-stream", "binary/octet-stream"}:
        return True
    return mime.startswith("image/")


def image_kind(filename: str, content_type: str | None) -> str | None:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime in _MIME_KIND:
        return _MIME_KIND[mime]
    ext = ""
    if "." in (filename or ""):
        ext = filename.rsplit(".", 1)[-1].lower()
    return _EXT_KIND.get(ext)


def sniff_kind(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def memory_user_text(text: str, image_count: int) -> str:
    """Text stored in SQLite. Image bytes stay out of history."""
    placeholder = f"[画像{image_count}枚]" if image_count > 0 else ""
    cleaned = (text or "").strip()
    if cleaned and placeholder:
        return f"{cleaned}\n{placeholder}"
    return cleaned or placeholder


def gif_first_frame_png(data: bytes) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        image.seek(0)
        frame = image.convert("RGBA")
        buffer = io.BytesIO()
        frame.save(buffer, format="PNG")
        return buffer.getvalue()


def to_data_url(data: bytes, kind: str) -> str:
    if not data:
        raise ImageSkip("空")
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageSkip("大きすぎる")
    if kind == "gif":
        try:
            data = gif_first_frame_png(data)
        except Exception as exc:
            raise ImageSkip("gifを読めない") from exc
        kind = "png"
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageSkip("大きすぎる")
    mime = _KIND_MIME[kind]
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def prepare_batch(candidates: list[ImageCandidate], *, limit: int = MAX_IMAGES) -> ImageBatch:
    data_urls: list[str] = []
    unreadable = 0
    skipped_non_image = 0
    considered = 0
    for candidate in candidates:
        kind = image_kind(candidate.filename, candidate.content_type) or sniff_kind(candidate.data)
        if kind is None:
            skipped_non_image += 1
            continue
        considered += 1
        if len(data_urls) >= limit:
            continue
        try:
            data_urls.append(to_data_url(candidate.data, kind))
        except ImageSkip:
            unreadable += 1
            log.info("画像をスキップしました name=%s", candidate.filename or "?")
    truncated = considered > limit
    return ImageBatch(
        data_urls=data_urls,
        accepted=len(data_urls),
        unreadable=unreadable,
        skipped_non_image=skipped_non_image,
        truncated=truncated,
    )


def fetch_https_image(url: str, *, limit: int = MAX_IMAGE_BYTES, timeout: float = _FETCH_TIMEOUT_SECONDS) -> tuple[bytes, str | None]:
    if not url.startswith("https://"):
        raise ImageSkip("https以外")
    request = urllib.request.Request(url, headers={"User-Agent": "ayako-bot"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type")
            data = response.read(limit + 1)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise ImageSkip("取得できない") from exc
    if len(data) > limit:
        raise ImageSkip("大きすぎる")
    return data, content_type


def filename_for_bytes(data: bytes) -> str:
    kind = sniff_kind(data) or "png"
    if kind == "gif":
        kind = "png"
    ext = "jpg" if kind == "jpeg" else kind
    return f"ayako.{ext}"
